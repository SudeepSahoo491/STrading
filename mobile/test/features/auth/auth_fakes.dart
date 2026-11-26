import 'dart:async';
import 'dart:convert';
import 'dart:io' show SocketException;
import 'dart:typed_data';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:strading/core/config/app_config.dart';
import 'package:strading/core/logging/app_logger.dart';
import 'package:strading/core/network/pinning.dart';
import 'package:strading/core/providers.dart';
import 'package:strading/core/security/device_key.dart';
import 'package:strading/core/security/secure_store.dart';
import 'package:strading/core/security/token_store.dart';
import 'package:strading/features/auth/application/auth_providers.dart';
import 'package:strading/features/auth/data/phone_verifier.dart';
import 'package:strading/features/owned/application/owned_auto_delivery.dart';

/// An in-memory stand-in for the Keystore-backed store.
class MemoryStore implements SecureKeyValueStore {
  final Map<String, String> values = {};

  @override
  Future<void> delete(String key) async => values.remove(key);

  @override
  Future<void> deleteAll() async => values.clear();

  @override
  Future<String?> read(String key) async => values[key];

  @override
  Future<void> write(String key, String value) async => values[key] = value;
}

class FakeCache implements ProtectedContentCache {
  int purges = 0;

  @override
  Future<void> purgeAll() async => purges++;
}

typedef Handler = http.Response Function(http.Request request);

http.Response json(int status, Map<String, Object?> body, {Map<String, String> headers = const {}}) =>
    http.Response(jsonEncode(body), status, headers: {'content-type': 'application/json', ...headers});

http.Response ok(Object? data, {int status = 200}) =>
    json(status, {'success': true, 'data': data, 'request_id': 'REQ-OK'});

http.Response err(int status, String code, {Map<String, Object?> extra = const {}}) => json(status, {
  'success': false,
  'error': {'code': code, 'message': 'Safe message.', ...extra},
  'request_id': 'REQ-ERR',
});

Map<String, Object?> tokens(String suffix) => {
  'token_type': 'Bearer',
  'access_token': 'access-$suffix',
  'access_token_expires_in': 600,
  'refresh_token': 'refresh-$suffix',
  'refresh_token_expires_in': 2592000,
};

Map<String, Object?> user({String status = 'ACTIVE', List<Map<String, String>> terms = const []}) => {
  'public_id': 'USR-ABCDEFGHJKMN',
  'username': 'asha',
  'phone_last4': '3210',
  'status': status,
  'capabilities': {'can_buy': terms.isEmpty, 'can_sell': terms.isEmpty, 'can_create': terms.isEmpty},
  'terms_required': terms,
  'behaviour_points_display': '10.0 / 10',
};

/// A scripted consumer API. Each path has a queue of handlers (the last one repeats).
class FakeBackend {
  final Map<String, List<Handler>> routes = {};
  final List<http.Request> requests = [];
  bool offline = false;

  /// Requests to these paths wait until the completer completes (loading states).
  final Map<String, Completer<void>> holds = {};

  void on(String path, Handler handler) => routes.putIfAbsent(path, () => []).add(handler);

  void reset(String path, Handler handler) => routes[path] = [handler];

  List<http.Request> to(String path) => requests.where((r) => r.url.path == path).toList();

  MockClient get client => MockClient((request) async {
    requests.add(request);
    if (offline) throw const SocketException('offline');
    final hold = holds[request.url.path];
    if (hold != null) await hold.future;
    final queue = routes[request.url.path];
    if (queue == null || queue.isEmpty) return err(404, 'NOT_FOUND');
    final handler = queue.length > 1 ? queue.removeAt(0) : queue.first;
    return handler(request);
  });

  /// The usual happy path for an existing account.
  void existingAccount({Map<String, Object?>? account}) {
    on('/v1/auth/start', (_) => ok({'nonce': 'nonce-1', 'expires_in_seconds': 600}));
    on('/v1/auth/verify', (_) => ok({'outcome': 'SIGNED_IN', 'tokens': tokens('1'), 'user': account ?? user()}));
    on('/v1/auth/refresh', (_) => ok(tokens('2')));
    on('/v1/me', (_) => ok(account ?? user()));
    on('/v1/auth/logout', (_) => ok({'status': 'OK'}));
  }
}

class FakeVerification implements PhoneVerification {
  FakeVerification(this.verifier);

  final FakePhoneVerifier verifier;

  @override
  Future<String> confirm(String code) async {
    verifier.confirmed.add(code);
    final failure = verifier.confirmFailure;
    if (failure != null) throw PhoneVerificationFailure(failure);
    return 'firebase-id-token';
  }
}

class FakePhoneVerifier implements PhoneVerifier {
  final List<String> sentTo = [];
  final List<String> confirmed = [];
  PhoneVerificationFailureKind? sendFailure;
  PhoneVerificationFailureKind? confirmFailure;

  @override
  Future<PhoneVerification> sendCode(String phoneE164, {PhoneVerification? resendOf}) async {
    sentTo.add(phoneE164);
    final failure = sendFailure;
    if (failure != null) throw PhoneVerificationFailure(failure);
    return FakeVerification(this);
  }
}

/// A container wired like bootstrap, with fakes at the edges.
class AuthHarness {
  AuthHarness({
    String environment = 'local',
    DateTime? now,
    List<Override> overrides = const [],
    bool autoDelivery = false,
  }) : _now = now ?? DateTime.utc(2026, 10, 6, 12) {
    container = ProviderContainer(
      overrides: [
        appConfigProvider.overrideWithValue(
          environment == 'local'
              ? AppConfig.create(environment: 'local', apiBaseUrl: 'http://10.0.2.2:8000')
              : AppConfig.create(
                  environment: environment,
                  apiBaseUrl: 'https://api.example.test',
                  // Staging/production need two pins; the HTTP client is a fake here.
                  pinning: const PinningPolicy(trustedCertificateAssets: ['pins/primary.pem', 'pins/backup.pem']),
                  cloudProjectNumber: '1059947366395',
                ),
        ),
        httpClientProvider.overrideWithValue(backend.client),
        loggerProvider.overrideWithValue(AppLogger(sink: logs.add, enabled: true)),
        secureStoreProvider.overrideWithValue(store),
        sessionCleanupProvider.overrideWith(
          // The account snapshot is purged as in production (D-099); the protected media
          // store is a native channel, so the fake cache stands in for it here.
          (ref) => SessionCleanup(
            tokens: ref.watch(tokenStoreProvider),
            caches: [ref.watch(accountSnapshotProvider), cache],
          ),
        ),
        phoneVerifierProvider.overrideWithValue(verifier),
        sessionGuardProvider.overrideWith((ref) => ref.watch(sessionManagerProvider)),
        installationIdReaderProvider.overrideWith((ref) => ref.watch(installationIdProvider).read),
        // The Keystore is a native channel; widget tests run without a device key (D-139).
        deviceKeySignerProvider.overrideWithValue(NoDeviceKey()),
        clockProvider.overrideWithValue(() => _now),
        // D-156: the automatic Owned Things download is off unless a test switches it on
        // (owned_auto_delivery_test.dart); the other tests cover the manual flows.
        ownedAutoDeliveryEnabledProvider.overrideWithValue(autoDelivery),
        ...overrides,
      ],
    );
  }

  final FakeBackend backend = FakeBackend();
  final MemoryStore store = MemoryStore();
  final FakeCache cache = FakeCache();
  final FakePhoneVerifier verifier = FakePhoneVerifier();
  final List<String> logs = [];
  late final ProviderContainer container;
  DateTime _now;

  void advance(Duration duration) => _now = _now.add(duration);

  Future<void> storeSession() async {
    store.values['session.access_token'] = 'access-0';
    store.values['session.refresh_token'] = 'refresh-0';
  }

  void dispose() => container.dispose();
}

/// No device key enrolled: requests carry no proof headers (the local backend stub accepts that).
class NoDeviceKey implements DeviceKeySigner {
  @override
  Future<Uint8List?> publicKey() async => null;

  @override
  Future<List<Uint8List>> generate(Uint8List challenge) async => throw const DeviceKeyUnavailable('UNSUPPORTED');

  @override
  Future<Uint8List> sign(Uint8List message) async => throw const DeviceKeyUnavailable('NO_KEY');

  @override
  Future<void> delete() async {}
}
