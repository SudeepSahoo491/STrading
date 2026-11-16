import 'dart:convert';
import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/core/logging/app_logger.dart';
import 'package:strading/core/network/api_client.dart';
import 'package:strading/core/security/device_key.dart';
import 'package:strading/core/security/integrity.dart';

/// A stand-in for the Keystore key: records what it was asked to sign.
class FakeSigner implements DeviceKeySigner {
  FakeSigner({this.spki});

  Uint8List? spki;
  final List<Uint8List> signed = [];
  List<Uint8List> chain = [
    Uint8List.fromList([1, 2]),
    Uint8List.fromList([3]),
  ];
  Object? generateError;
  Uint8List? lastChallenge;

  @override
  Future<Uint8List?> publicKey() async => spki;

  @override
  Future<List<Uint8List>> generate(Uint8List challenge) async {
    if (generateError != null) throw generateError!;
    lastChallenge = challenge;
    spki = Uint8List.fromList(List<int>.generate(91, (i) => i));
    return chain;
  }

  @override
  Future<Uint8List> sign(Uint8List message) async {
    signed.add(message);
    return Uint8List.fromList([0x30, 0x06, 0x02, 0x01, 0x01, 0x02, 0x01, 0x02]);
  }

  @override
  Future<void> delete() async => spki = null;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('device proof (D-139)', () {
    final spki = Uint8List.fromList(List<int>.generate(91, (i) => 255 - i));

    test('the key ID is base64url SHA-256 of the SubjectPublicKeyInfo, no padding', () {
      final id = DeviceProof.keyIdOf(spki);
      expect(id, base64Url.encode(sha256.convert(spki).bytes).replaceAll('=', ''));
      expect(id.length, 43);
    });

    test('the canonical message matches the backend format byte for byte', () {
      final message = DeviceProof.canonical(
        method: 'post',
        path: '/v1/auth/verify',
        body: utf8.encode('{"x":1}'),
        timestamp: 1763294400,
        jti: 'AAAAAAAAAAAAAAAAAAAAAA',
        keyId: 'kid',
      );
      // backend/src/strading/auth/device_proof.py::canonical joins these with "\n".
      final expected = [
        'STrading-PoP-v1',
        'POST',
        '/v1/auth/verify',
        sha256.convert(utf8.encode('{"x":1}')).toString(),
        '1763294400',
        'AAAAAAAAAAAAAAAAAAAAAA',
        'kid',
      ].join('\n');
      expect(utf8.decode(message), expected);
    });

    test('headers carry the key ID and ts.jti.signature, signed over the canonical bytes', () async {
      final signer = FakeSigner(spki: spki);
      final proof = DeviceProof(signer, now: () => DateTime.utc(2026, 11, 16, 12));
      final headers = await proof.headers(method: 'GET', path: '/v1/me', body: const []);
      expect(headers[DeviceProof.keyHeader], DeviceProof.keyIdOf(spki));
      final parts = headers[DeviceProof.proofHeader]!.split('.');
      expect(parts, hasLength(3));
      expect(parts[0], '${DateTime.utc(2026, 11, 16, 12).millisecondsSinceEpoch ~/ 1000}');
      expect(base64Url.decode(base64Url.normalize(parts[1])), hasLength(16));
      expect(
        signer.signed.single,
        DeviceProof.canonical(
          method: 'GET',
          path: '/v1/me',
          body: const [],
          timestamp: int.parse(parts[0]),
          jti: parts[1],
          keyId: DeviceProof.keyIdOf(spki),
        ),
      );
    });

    test('every proof gets a fresh jti', () async {
      final proof = DeviceProof(FakeSigner(spki: spki));
      final a = await proof.headers(method: 'GET', path: '/v1/me', body: const []);
      final b = await proof.headers(method: 'GET', path: '/v1/me', body: const []);
      expect(a[DeviceProof.proofHeader]!.split('.')[1], isNot(b[DeviceProof.proofHeader]!.split('.')[1]));
    });

    test('without an enrolled key no proof headers are produced (the server then asks for one)', () async {
      final headers = await DeviceProof(FakeSigner()).headers(method: 'GET', path: '/v1/me', body: const []);
      expect(headers, isEmpty);
    });
  });

  group('request hash (Play Integrity binding, D-139)', () {
    test('matches the backend: base64url SHA-256 of METHOD, path and the body digest', () {
      final body = utf8.encode('{"nonce":"n"}');
      final inner = 'POST\n/v1/auth/verify\n${sha256.convert(body)}';
      expect(
        ApiClient.requestHash('post', '/v1/auth/verify', body),
        base64Url.encode(sha256.convert(utf8.encode(inner)).bytes).replaceAll('=', ''),
      );
      expect(ApiClient.requestHash('GET', '/v1/me', const []), hasLength(43));
    });

    test('byte-identical to values computed by the backend (cross-language pin)', () {
      // backend: play_integrity.request_hash('POST', '/v1/auth/verify', b'{"nonce":"n"}')
      expect(
        ApiClient.requestHash('POST', '/v1/auth/verify', utf8.encode('{"nonce":"n"}')),
        '0847xuJ7ixJ-lvQpSUkCh7auzBh2euB8_e7tYZnPd0Y',
      );
      // backend: device_proof.canonical(method='GET', path='/v1/me', body=b'', timestamp=1763294400,
      //   jti='AAAAAAAAAAAAAAAAAAAAAA', scope='kid').hex()
      final message = DeviceProof.canonical(
        method: 'GET',
        path: '/v1/me',
        body: const [],
        timestamp: 1763294400,
        jti: 'AAAAAAAAAAAAAAAAAAAAAA',
        keyId: 'kid',
      );
      expect(
        message.map((b) => b.toRadixString(16).padLeft(2, '0')).join(),
        '5354726164696e672d506f502d76310a4745540a2f76312f6d650a653362306334343239386663316331343961666266'
        '346338393936666239323432376165343165343634396239333463613439353939316237383532623835350a3137363332'
        '39343430300a414141414141414141414141414141414141414141410a6b6964',
      );
    });
  });

  group('Play Integrity provider (fake platform channel)', () {
    const channel = MethodChannel('test/play_integrity');
    late List<MethodCall> calls;
    late List<Object> tokenResults;

    setUp(() {
      calls = [];
      tokenResults = [];
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call);
        if (call.method == 'prepare') return true;
        final next = tokenResults.removeAt(0);
        if (next is PlatformException) throw next;
        return next;
      });
    });

    tearDown(() {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(channel, null);
    });

    PlayIntegrityProvider provider() =>
        PlayIntegrityProvider(cloudProjectNumber: 1059947366395, logger: AppLogger(), channel: channel);

    test('prepares once with the Cloud project number and binds each token to the request hash', () async {
      tokenResults = ['token-a', 'token-b'];
      final p = provider();
      expect(await p.tokenFor(requestBinding: 'hash-1'), 'token-a');
      expect(await p.tokenFor(requestBinding: 'hash-2'), 'token-b');
      expect(calls.where((c) => c.method == 'prepare'), hasLength(1));
      expect(calls.first.arguments, {'cloudProjectNumber': 1059947366395});
      expect(
        [for (final c in calls.where((c) => c.method == 'token')) (c.arguments as Map)['requestHash']],
        ['hash-1', 'hash-2'],
      );
    });

    test('an expired provider is prepared again once', () async {
      tokenResults = [PlatformException(code: 'PROVIDER_INVALID'), 'token-c'];
      expect(await provider().tokenFor(requestBinding: 'h'), 'token-c');
      expect(calls.where((c) => c.method == 'prepare'), hasLength(2));
    });

    test('a transient failure yields no token (the server refuses; nothing is faked)', () async {
      tokenResults = [PlatformException(code: 'NETWORK')];
      expect(await provider().tokenFor(requestBinding: 'h'), isNull);
    });
  });
}
