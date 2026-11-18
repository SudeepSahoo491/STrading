/// End-to-end sign-in against the real local stack: the API (PostgreSQL, Redis) and the
/// Firebase Auth emulator from `docker compose up --build -d` (D-092). It drives the
/// app's own controllers, repository, session manager and API client over real HTTP;
/// only the Firebase plugin is replaced by the emulator's REST API (the plugin needs
/// an Android device, and this phase builds no APK). Nothing here talks to a real
/// Firebase project.
///
/// Run: `flutter test test_e2e --concurrency=1` with the stack up (the B6 test exhausts
/// the per-IP refresh limit, so no other end-to-end file may run beside it). Without it the tests skip, unless
/// STRADING_REQUIRE_E2E=1 turns that into a failure.
library;

import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:strading/core/config/app_config.dart';
import 'package:strading/core/logging/app_logger.dart';
import 'package:strading/core/network/api_failure.dart';
import 'package:strading/core/providers.dart';
import 'package:strading/core/security/secure_store.dart';
import 'package:strading/features/auth/application/auth_providers.dart';
import 'package:strading/features/auth/application/session_controller.dart';
import 'package:strading/features/auth/application/sign_in_controller.dart';
import 'package:strading/features/auth/data/phone_verifier.dart';

import 'fixture_accounts.dart';

const _api = 'http://127.0.0.1:8000';
const _emulator = 'http://127.0.0.1:9099';
const _project = 'demo-strading';

class _MemoryStore implements SecureKeyValueStore {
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

/// The Firebase Auth emulator's REST API in place of the Android plugin.
class _EmulatorVerifier implements PhoneVerifier {
  @override
  Future<PhoneVerification> sendCode(String phoneE164, {PhoneVerification? resendOf}) async {
    final response = await http.post(
      Uri.parse('$_emulator/identitytoolkit.googleapis.com/v1/accounts:sendVerificationCode?key=demo-api-key'),
      headers: {'content-type': 'application/json'},
      body: jsonEncode({'phoneNumber': phoneE164}),
    );
    if (response.statusCode != 200) throw const PhoneVerificationFailure(PhoneVerificationFailureKind.failed);
    final session = (jsonDecode(response.body) as Map<String, Object?>)['sessionInfo']! as String;
    return _EmulatorVerification(session);
  }
}

class _EmulatorVerification implements PhoneVerification {
  _EmulatorVerification(this.session);

  final String session;

  @override
  Future<String> confirm(String code) async {
    final response = await http.post(
      Uri.parse('$_emulator/identitytoolkit.googleapis.com/v1/accounts:signInWithPhoneNumber?key=demo-api-key'),
      headers: {'content-type': 'application/json'},
      body: jsonEncode({'sessionInfo': session, 'code': code}),
    );
    if (response.statusCode != 200) {
      throw const PhoneVerificationFailure(PhoneVerificationFailureKind.invalidCode);
    }
    return (jsonDecode(response.body) as Map<String, Object?>)['idToken']! as String;
  }
}

class _Stack {
  _Stack(this.store) {
    container = ProviderContainer(
      overrides: [
        appConfigProvider.overrideWithValue(
          AppConfig.create(environment: 'local', apiBaseUrl: _api, firebaseAuthEmulator: '127.0.0.1:9099'),
        ),
        httpClientProvider.overrideWithValue(http.Client()),
        loggerProvider.overrideWithValue(AppLogger(sink: logs.add, enabled: true)),
        secureStoreProvider.overrideWithValue(store),
        phoneVerifierProvider.overrideWithValue(verifier),
        sessionGuardProvider.overrideWith((ref) => ref.watch(sessionManagerProvider)),
      ],
    );
  }

  final _MemoryStore store;
  final _EmulatorVerifier verifier = _EmulatorVerifier();
  final List<String> logs = [];
  late final ProviderContainer container;

  SignInController get signIn => container.read(signInControllerProvider.notifier);
  SessionState get session => container.read(sessionControllerProvider);

  Future<void> started() async {
    container.read(sessionControllerProvider);
    for (var i = 0; i < 200 && session is SessionChecking; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 20));
    }
  }

  /// Phone step, then the code the emulator generated for it (no SMS is sent).
  Future<void> signInWith(String national) async {
    await signIn.submitPhone(national);
    expect(container.read(signInControllerProvider).error, isNull);
    final response = await http.get(Uri.parse('$_emulator/emulator/v1/projects/$_project/verificationCodes'));
    final codes = (jsonDecode(response.body) as Map<String, Object?>)['verificationCodes']! as List<Object?>;
    final latest = codes.cast<Map<String, Object?>>().lastWhere((c) => c['phoneNumber'] == '+91$national');
    await signIn.submitCode(latest['code']! as String);
  }

  void dispose() => container.dispose();
}

Future<bool> _reachable() async {
  try {
    final api = await http.get(Uri.parse('$_api/health/ready')).timeout(const Duration(seconds: 5));
    final emulator = await http.get(Uri.parse('$_emulator/')).timeout(const Duration(seconds: 5));
    return api.statusCode == 200 && emulator.statusCode < 500;
  } on Object {
    return false;
  }
}

void main() {
  late bool up;
  // A fresh phone each run keeps the per-phone start limit (5 per hour) out of the way.
  final national = '9${List.generate(9, (_) => Random.secure().nextInt(10)).join()}';
  final username = 'e2e_${Random.secure().nextInt(1 << 30).toRadixString(36)}';
  final store = _MemoryStore();

  setUpAll(() async {
    up = await _reachable();
    if (!up && Platform.environment['STRADING_REQUIRE_E2E'] == '1') {
      fail('The local stack is required (docker compose up --build -d).');
    }
  });

  test('a number with no account is told to register on the website (D-143)', () async {
    if (!up) return markTestSkipped('local stack not running');
    final stack = _Stack(store);
    addTearDown(stack.dispose);
    await stack.started();
    final stranger = '8${List.generate(9, (_) => Random.secure().nextInt(10)).join()}';
    await stack.signIn.submitPhone(stranger);
    final response = await http.get(Uri.parse('$_emulator/emulator/v1/projects/$_project/verificationCodes'));
    final codes = (jsonDecode(response.body) as Map<String, Object?>)['verificationCodes']! as List<Object?>;
    final sent = codes.cast<Map<String, Object?>>().where((c) => c['phoneNumber'] == '+91$stranger').toList();
    if (sent.isNotEmpty) {
      // The local stack keeps app registration on for fixtures; the app still never registers.
      await stack.signIn.submitCode(sent.last['code']! as String);
    }
    final flow = stack.container.read(signInControllerProvider);
    expect(flow.step, SignInStep.phone);
    expect(flow.error ?? flow.notice, SignInText.notRegistered);
    expect(stack.session, isA<SignedOut>());
  });

  test('a member registered on the website signs in through the app and the real API', () async {
    if (!up) return markTestSkipped('local stack not running');
    await createFixtureAccount(
      api: _api,
      emulator: _emulator,
      project: _project,
      national: national,
      username: username,
    );
    final stack = _Stack(store);
    addTearDown(stack.dispose);
    await stack.started();
    expect(stack.session, isA<SignedOut>());

    await stack.signInWith(national);
    final session = stack.session;
    expect(session, isA<SignedInSession>());
    expect((session as SignedInSession).account.username, username);
    expect(session.account.phoneLast4, national.substring(6));
    expect(store.values['session.refresh_token'], isNotNull);
    for (final line in stack.logs) {
      expect(line, isNot(contains(national)));
      expect(line, isNot(contains(store.values['session.refresh_token']!)));
    }
  });

  test('a stored session is restored with a rotated refresh token', () async {
    if (!up) return markTestSkipped('local stack not running');
    final before = store.values['session.refresh_token'];
    final stack = _Stack(store);
    addTearDown(stack.dispose);
    await stack.started();
    expect(stack.session, isA<SignedInSession>());
    expect(store.values['session.refresh_token'], isNot(before));
  });

  test('presenting a rotated refresh token again ends the session (reuse detection)', () async {
    if (!up) return markTestSkipped('local stack not running');
    final stolen = store.values['session.refresh_token']!;
    final stack = _Stack(store);
    addTearDown(stack.dispose);
    await stack.started(); // rotates
    final repo = stack.container.read(authRepositoryProvider);
    await expectLater(
      repo.refresh(stolen),
      throwsA(isA<ApiFailure>().having((f) => f.code, 'code', 'SESSION_REVOKED')),
    );
    await stack.container.read(sessionControllerProvider.notifier).restore();
    expect(stack.session, isA<SignedOut>());
    expect(store.values.containsKey('session.refresh_token'), isFalse);
  });

  test('the existing account signs in again, then signs out on the server', () async {
    if (!up) return markTestSkipped('local stack not running');
    final stack = _Stack(store);
    addTearDown(stack.dispose);
    await stack.started();
    await stack.signInWith(national);
    expect(stack.session, isA<SignedInSession>(), reason: 'an existing phone signs straight in');
    final refresh = store.values['session.refresh_token']!;

    await stack.container.read(sessionControllerProvider.notifier).signOut();
    await Future<void>.delayed(Duration.zero);
    expect(stack.session, isA<SignedOut>());
    expect(store.values.containsKey('session.refresh_token'), isFalse);
    await expectLater(
      stack.container.read(authRepositoryProvider).refresh(refresh),
      throwsA(isA<ApiFailure>().having((f) => f.code, 'code', 'SESSION_REVOKED')),
    );
  });

  test('B6: the refresh limit answers 429 with a retry time and no session is assumed', () async {
    if (!up) return markTestSkipped('local stack not running');
    final stack = _Stack(store);
    addTearDown(stack.dispose);
    await stack.started();
    final repo = stack.container.read(authRepositoryProvider);
    ApiFailure? limited;
    for (var i = 0; i < 400 && limited == null; i++) {
      try {
        await repo.refresh('rt_${'e' * 43}');
      } on ApiFailure catch (failure) {
        if (failure.kind == ApiFailureKind.rateLimited) limited = failure;
      }
    }
    expect(limited, isNotNull, reason: 'the default limit is 300 per minute per address');
    expect(limited!.code, 'RATE_LIMITED');
    expect(limited.retryAfter, isNotNull);
    expect(limited.retryAfter!.inSeconds, inInclusiveRange(1, 60));

    store.values['session.refresh_token'] = 'rt_${'k' * 43}';
    store.values['session.access_token'] = 'expired';
    await stack.container.read(sessionControllerProvider.notifier).restore();
    expect(stack.session, isA<SessionUnavailable>());
    expect(store.values['session.refresh_token'], 'rt_${'k' * 43}', reason: 'tokens are kept for the retry');
  });
}
