import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:strading_super_admin/core/api_client.dart';
import 'package:strading_super_admin/core/session.dart';

import 'support/fakes.dart';

void main() {
  late FakeSecurity security;
  setUp(() => security = FakeSecurity());

  SessionManager managerWith(Handler handler) => SessionManager(transportWith(handler), security);

  group('tokens', () {
    test('the access token is never written to the sealed store', () async {
      final session = managerWith((_) async => envelope({}));
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      final sealed = security.sealed.values.join();
      expect(sealed, isNot(contains('access-1')));
      expect(sealed, contains('refresh-1'));
    });

    test('requests use the staff header and never Authorization', () async {
      late http.Request seen;
      final session = managerWith((request) async {
        seen = request;
        return envelope({});
      });
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      await session.call('GET', '/v1/admin/dashboard');
      expect(seen.headers['X-Staff-Session'], 'access-1');
      expect(seen.headers.keys.map((k) => k.toLowerCase()), isNot(contains('authorization')));
      expect(seen.headers.keys.map((k) => k.toLowerCase()), isNot(contains('cookie')));
    });
  });

  group('refresh', () {
    test('rotates, seals the new token and signs with the device key', () async {
      final session = managerWith((request) async {
        expect(request.url.path, '/v1/admin/auth/android/refresh');
        final body = jsonDecode(request.body) as Map<String, dynamic>;
        expect(body['refresh_token'], 'refresh-1');
        expect(body['proof'], 'signature-1');
        expect((body['nonce'] as String).length, greaterThanOrEqualTo(16));
        return envelope(tokenBody(generation: 2));
      });
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      await session.refresh();
      expect(session.tokens?.generation, 2);
      expect(security.sealed.values.join(), contains('refresh-2'));
      expect(utf8.decode(security.signed.single), contains('\nASN-AAAAAAAAAAAA\n1\n'));
    });

    test('an expired access token refreshes once and retries', () async {
      final paths = <String>[];
      final session = managerWith((request) async {
        paths.add(request.url.path);
        if (request.url.path.endsWith('refresh')) return envelope(tokenBody(generation: 2));
        return request.headers['X-Staff-Session'] == 'access-1'
            ? failure('UNAUTHENTICATED', 401)
            : envelope({'ok': true});
      });
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      final data = await session.call('GET', '/v1/admin/dashboard');
      expect(data['ok'], isTrue);
      expect(paths, hasLength(3));
    });

    test('simultaneous callers share one refresh', () async {
      var refreshes = 0;
      final gate = Completer<void>();
      final session = managerWith((request) async {
        refreshes += 1;
        await gate.future;
        return envelope(tokenBody(generation: 2));
      });
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      final both = Future.wait([session.refresh(), session.refresh(), session.refresh()]);
      gate.complete();
      await both;
      expect(refreshes, 1);
    });

    test('a lost response retries once with a new nonce and signature', () async {
      final nonces = <String>[];
      var attempts = 0;
      final session = managerWith((request) async {
        attempts += 1;
        nonces.add((jsonDecode(request.body) as Map<String, dynamic>)['nonce'] as String);
        if (attempts == 1) throw http.ClientException('connection reset');
        return envelope(tokenBody(generation: 3));
      });
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      await session.refresh();
      expect(session.tokens?.generation, 3);
      expect(nonces.toSet(), hasLength(2));
      expect(security.signed, hasLength(2));
    });

    test('still offline keeps the session for later', () async {
      final session = managerWith((request) async => throw http.ClientException('offline'));
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      await expectLater(session.refresh(), throwsA(isA<ApiFailure>()));
      expect(session.signedIn, isTrue);
      expect(security.sealed, isNotEmpty);
    });

    test('a refused refresh ends the session and clears local state', () async {
      var ended = 0;
      final session = managerWith((_) async => failure('SESSION_REVOKED', 401));
      session.onEnded = () => ended += 1;
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      await expectLater(session.refresh(), throwsA(isA<SessionEnded>()));
      expect(session.signedIn, isFalse);
      expect(security.sealed, isEmpty);
      expect(ended, 1);
    });
  });

  group('revocation', () {
    test('a revoked session ends at once, without a local timer', () async {
      var ended = 0;
      final session = managerWith((_) async => failure('SESSION_REVOKED', 401));
      session.onEnded = () => ended += 1;
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      await expectLater(session.call('GET', '/v1/admin/dashboard'), throwsA(isA<SessionEnded>()));
      expect(session.signedIn, isFalse);
      expect(ended, 1);
    });

    test('logout revokes on the server, then clears', () async {
      final paths = <String>[];
      final session = managerWith((request) async {
        paths.add(request.url.path);
        return envelope({'logged_out': true});
      });
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      await session.logout();
      expect(paths, ['/v1/admin/auth/logout']);
      expect(security.sealed, isEmpty);
      expect(session.signedIn, isFalse);
    });

    test('logout offline still clears this phone', () async {
      final session = managerWith((_) async => throw http.ClientException('offline'));
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      await session.logout();
      expect(security.sealed, isEmpty);
    });

    test('a cold start with no sealed session stays signed out', () async {
      final session = managerWith((_) async => fail('no request expected'));
      expect(await session.resume(), isFalse);
    });

    test('a cold start after revocation needs a full sign-in', () async {
      final session = managerWith((_) async => failure('SESSION_REVOKED', 401));
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      final restarted = managerWith((_) async => failure('SESSION_REVOKED', 401));
      expect(await restarted.resume(), isFalse);
      expect(security.sealed, isEmpty);
      expect(session.signedIn, isTrue); // only the restarted app talked to the server
    });

    test('a damaged sealed session is removed', () async {
      security.sealed['session.current'] = 'not json';
      final session = managerWith((_) async => fail('no request expected'));
      expect(await session.resume(), isFalse);
      expect(security.sealed, isEmpty);
    });
  });

  group('step-up', () {
    test('the server decides, and the retry keeps the idempotency key', () async {
      final keys = <String?>[];
      var calls = 0;
      final session = managerWith((request) async {
        calls += 1;
        keys.add(request.headers['Idempotency-Key']);
        return calls == 1 ? failure('STAFF_STEP_UP_REQUIRED', 403) : envelope({'done': true});
      });
      session.onStepUp = () async => true;
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      final data = await session.call(
        'POST',
        '/v1/admin/freezes',
        body: const <String, dynamic>{},
        headers: const {'Idempotency-Key': 'key-1'},
      );
      expect(data['done'], isTrue);
      expect(keys, ['key-1', 'key-1']);
    });

    test('a read never asks by itself', () async {
      var asked = 0;
      final session = managerWith((_) async => failure('STAFF_STEP_UP_REQUIRED', 403));
      session.onStepUp = () async {
        asked += 1;
        return true;
      };
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      await expectLater(session.call('GET', '/v1/admin/audit'), throwsA(isA<ApiFailure>()));
      expect(asked, 0);
    });

    test('simultaneous requests share one verification', () async {
      var asked = 0;
      final session = managerWith((_) async => envelope({'ok': true}));
      session.onStepUp = () async {
        asked += 1;
        await Future<void>.delayed(Duration.zero);
        return true;
      };
      final results = await Future.wait([session.verify(), session.verify()]);
      expect(results, [true, true]);
      expect(asked, 1);
    });

    test('a refused step-up never falls back to the action', () async {
      var calls = 0;
      final session = managerWith((_) async {
        calls += 1;
        return failure('STAFF_STEP_UP_REQUIRED', 403);
      });
      session.onStepUp = () async => false;
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      await expectLater(
        session.call('POST', '/v1/admin/freezes', body: const <String, dynamic>{}),
        throwsA(isA<ApiFailure>()),
      );
      expect(calls, 1);
    });

    test('step-up asks only once', () async {
      var asked = 0;
      final session = managerWith((_) async => failure('STAFF_STEP_UP_REQUIRED', 403));
      session.onStepUp = () async {
        asked += 1;
        return true;
      };
      await session.adopt(SessionTokens.fromServer(tokenBody()));
      await expectLater(
        session.call('POST', '/v1/admin/freezes', body: const <String, dynamic>{}),
        throwsA(isA<ApiFailure>()),
      );
      expect(asked, 1);
    });
  });
}
