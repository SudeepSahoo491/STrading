import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:strading_super_admin/core/api_client.dart';
import 'package:strading_super_admin/core/iap.dart';

String _jwt(DateTime expiresAt, {String sub = 'accounts.google.com:1'}) {
  String part(Map<String, Object> value) => base64Url.encode(utf8.encode(jsonEncode(value)));
  final exp = expiresAt.millisecondsSinceEpoch ~/ 1000;
  return '${part({'alg': 'RS256'})}.${part({'exp': exp, 'sub': sub})}.signature';
}

class _FakeAccounts implements GoogleAccounts {
  _FakeAccounts({this.silent, this.interactive});

  String? Function()? silent;
  String Function()? interactive;
  int silentCalls = 0;
  int interactiveCalls = 0;

  @override
  Future<String?> silentIdToken() async {
    silentCalls++;
    return silent?.call();
  }

  @override
  Future<String> interactiveIdToken() async {
    interactiveCalls++;
    final next = interactive;
    if (next == null) throw const IapSignInRequired();
    return next();
  }
}

void main() {
  final now = DateTime.utc(2026, 11, 11, 10);
  DateTime clock() => now;

  group('the IAP token', () {
    test('a valid token is reused until shortly before it expires', () async {
      final fresh = _jwt(now.add(const Duration(hours: 1)));
      final accounts = _FakeAccounts(silent: () => fresh);
      final tokens = IapTokens(accounts, clock: clock);
      expect(await tokens.current(), fresh);
      expect(await tokens.current(), fresh);
      expect(accounts.silentCalls, 1);
    });

    test('a token near expiry is renewed silently, without the account picker', () async {
      var token = _jwt(now.add(const Duration(minutes: 3)));
      final accounts = _FakeAccounts(silent: () => token);
      final tokens = IapTokens(accounts, clock: clock)..accept(token);
      token = _jwt(now.add(const Duration(hours: 1)));
      expect(await tokens.current(), token);
      expect(accounts.interactiveCalls, 0);
    });

    test('without a silent token the account picker is used', () async {
      final picked = _jwt(now.add(const Duration(hours: 1)));
      final accounts = _FakeAccounts(interactive: () => picked);
      expect(await IapTokens(accounts, clock: clock).current(), picked);
      expect(accounts.interactiveCalls, 1);
    });

    test('expired or malformed tokens are never kept', () {
      final tokens = IapTokens(_FakeAccounts(), clock: clock);
      expect(
        () => tokens.accept(_jwt(now.subtract(const Duration(minutes: 1)))),
        throwsA(isA<IapSignInRequired>()),
      );
      expect(() => tokens.accept('not.a.jwt'), throwsA(isA<IapSignInRequired>()));
      expect(() => tokens.accept('garbage'), throwsA(isA<IapSignInRequired>()));
    });

    test('the Google factor is always an interactive choice', () async {
      final picked = _jwt(now.add(const Duration(hours: 1)));
      final accounts = _FakeAccounts(silent: () => 'unused', interactive: () => picked);
      expect(await IapTokens(accounts, clock: clock).interactive(), picked);
      expect(accounts.silentCalls, 0);
    });
  });

  group('the admin transport behind IAP', () {
    final base = Uri.parse('https://admin-api.example.run.app');
    String ok() => jsonEncode({
      'success': true,
      'data': {'ok': 1},
      'request_id': 'REQ-1',
    });

    test('every request carries the Google token in Proxy-Authorization', () async {
      final token = _jwt(now.add(const Duration(hours: 1)));
      String? seen;
      final client = MockClient((request) async {
        seen = request.headers['Proxy-Authorization'];
        expect(request.headers.containsKey('Authorization'), isFalse);
        return http.Response(ok(), 200);
      });
      final transport = ApiTransport(
        base,
        client: client,
        iap: IapTokens(_FakeAccounts(silent: () => token), clock: clock),
      );
      await transport.send('GET', '/v1/admin/auth/session');
      expect(seen, 'Bearer $token');
    });

    test('an IAP refusal renews the token once and retries', () async {
      final first = _jwt(now.add(const Duration(hours: 1)), sub: 'accounts.google.com:old');
      final second = _jwt(now.add(const Duration(hours: 1)), sub: 'accounts.google.com:new');
      final tokens = [first, second];
      final seen = <String?>[];
      final client = MockClient((request) async {
        seen.add(request.headers['Proxy-Authorization']);
        return seen.length == 1
            ? http.Response('Invalid IAP credentials: JWT audience doesn\'t match', 401)
            : http.Response(ok(), 200);
      });
      final transport = ApiTransport(
        base,
        client: client,
        iap: IapTokens(_FakeAccounts(silent: () => tokens.removeAt(0)), clock: clock),
      );
      expect(await transport.send('GET', '/v1/admin/auth/session'), {'ok': 1});
      expect(seen, ['Bearer $first', 'Bearer $second']);
    });

    test('a second IAP refusal asks for the Google account again', () async {
      final token = _jwt(now.add(const Duration(hours: 1)));
      var calls = 0;
      final client = MockClient((request) async {
        calls++;
        return http.Response('Invalid IAP credentials', 401);
      });
      final transport = ApiTransport(
        base,
        client: client,
        iap: IapTokens(_FakeAccounts(silent: () => token), clock: clock),
      );
      await expectLater(
        transport.send('GET', '/v1/admin/auth/session'),
        throwsA(isA<ApiFailure>().having((f) => f.code, 'code', 'IAP_REQUIRED')),
      );
      expect(calls, 2);
    });

    test('an API error (our JSON) is not mistaken for an IAP refusal', () async {
      final token = _jwt(now.add(const Duration(hours: 1)));
      var calls = 0;
      final client = MockClient((request) async {
        calls++;
        return http.Response(
          jsonEncode({
            'success': false,
            'error': {'code': 'UNAUTHENTICATED', 'message': 'Authentication is required.'},
            'request_id': 'REQ-2',
          }),
          401,
        );
      });
      final transport = ApiTransport(
        base,
        client: client,
        iap: IapTokens(_FakeAccounts(silent: () => token), clock: clock),
      );
      await expectLater(
        transport.send('GET', '/v1/admin/auth/session'),
        throwsA(isA<ApiFailure>().having((f) => f.code, 'code', 'UNAUTHENTICATED')),
      );
      expect(calls, 1);
    });

    test('no Google account means no request at all', () async {
      var calls = 0;
      final client = MockClient((request) async {
        calls++;
        return http.Response(ok(), 200);
      });
      final transport = ApiTransport(
        base,
        client: client,
        iap: IapTokens(_FakeAccounts(), clock: clock),
      );
      await expectLater(
        transport.send('GET', '/v1/admin/auth/session'),
        throwsA(isA<ApiFailure>().having((f) => f.code, 'code', 'IAP_REQUIRED')),
      );
      expect(calls, 0);
    });
  });
}
