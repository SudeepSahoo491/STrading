import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:strading/app/app_info.dart';
import 'package:strading/features/auth/application/session_controller.dart';
import 'package:strading/features/auth/application/sign_in_controller.dart';
import 'package:strading/features/auth/data/phone_verifier.dart';

import 'auth_fakes.dart';

void main() {
  late AuthHarness h;

  setUp(() {
    h = AuthHarness();
    h.container.read(sessionControllerProvider);
  });
  tearDown(() => h.dispose());

  SignInController controller() => h.container.read(signInControllerProvider.notifier);
  SignInState state() => h.container.read(signInControllerProvider);
  SessionState session() => h.container.read(sessionControllerProvider);

  Future<void> settle() => Future<void>.delayed(Duration.zero);

  group('phone step', () {
    test('an invalid number stays local: nothing is sent', () async {
      await settle();
      await controller().submitPhone('98765');
      expect(state().error, SignInText.invalidPhone);
      expect(h.backend.requests, isEmpty);
      expect(h.verifier.sentTo, isEmpty);
    });

    test('start carries the E.164 number and the integrity stub, then the code is sent', () async {
      h.backend.existingAccount();
      await settle();
      await controller().submitPhone('+91 98765 43210');
      final start = h.backend.to('/v1/auth/start').single;
      expect(jsonDecode(start.body), {'phone': '+919876543210'});
      expect(start.headers['X-Integrity-Token'], 'stub-pass');
      expect(start.headers.containsKey('Authorization'), isFalse);
      expect(h.verifier.sentTo, ['+919876543210']);
      expect(state().step, SignInStep.code);
      expect(state().maskedPhone, 'XXXXXX3210');
      expect(state().resendAvailableAt, isNotNull);
    });

    test('a server validation error on the phone is the invalid-number message', () async {
      h.backend.on('/v1/auth/start', (_) => err(400, 'VALIDATION_ERROR', extra: {'details': []}));
      await settle();
      await controller().submitPhone('9876543210');
      expect(state().step, SignInStep.phone);
      expect(state().error, SignInText.invalidPhone);
    });

    test('rate limited: the wait is shown in minutes and the action stays blocked until it passes', () async {
      h.backend.on('/v1/auth/start', (_) => err(429, 'RATE_LIMITED', extra: {'retry_after_seconds': 150}));
      await settle();
      await controller().submitPhone('9876543210');
      expect(state().error, 'Too many attempts, try again in 3 min');
      expect(controller().isRateLimited(), isTrue);
      await controller().submitPhone('9876543210');
      expect(h.backend.to('/v1/auth/start'), hasLength(1), reason: 'blocked while limited');
      h.advance(const Duration(seconds: 151));
      expect(controller().isRateLimited(), isFalse);
    });

    test('offline: a calm message and no session', () async {
      h.backend.offline = true;
      await settle();
      await controller().submitPhone('9876543210');
      expect(state().error, SignInText.offline);
      expect(session(), isA<SignedOut>());
    });

    test('an integrity failure opens the integrity state', () async {
      h.backend.on('/v1/auth/start', (_) => err(403, 'INTEGRITY_CHECK_FAILED'));
      await settle();
      await controller().submitPhone('9876543210');
      expect(session(), isA<IntegrityBlocked>());
    });

    test('a server failure is generic and never shows internals', () async {
      h.backend.on('/v1/auth/start', (_) => err(500, 'INTERNAL_ERROR'));
      await settle();
      await controller().submitPhone('9876543210');
      expect(state().error, SignInText.generic);
    });

    test('no provider in this build: sign-in unavailable, nothing pretends to work', () async {
      h.backend.existingAccount();
      h.verifier.sendFailure = PhoneVerificationFailureKind.unavailable;
      await settle();
      await controller().submitPhone('9876543210');
      expect(state().step, SignInStep.phone);
      expect(state().error, SignInText.unavailable);
    });
  });

  group('code step', () {
    Future<void> toCode() async {
      await settle();
      await controller().submitPhone('9876543210');
      expect(state().step, SignInStep.code);
    }

    test('an existing account signs in: tokens are stored and the session is the server account', () async {
      h.backend.existingAccount();
      await toCode();
      await controller().submitCode('482913');
      final verify = jsonDecode(h.backend.to('/v1/auth/verify').single.body) as Map<String, Object?>;
      expect(verify['firebase_id_token'], 'firebase-id-token');
      expect(verify['nonce'], 'nonce-1');
      final client = verify['client']! as Map<String, Object?>;
      expect(client['platform'], 'ANDROID');
      expect(client['app_version'], kAppVersion);
      expect(client['installation_id'], isA<String>());
      expect(h.store.values['session.access_token'], 'access-1');
      expect(h.store.values['session.refresh_token'], 'refresh-1');
      final current = session();
      expect(current, isA<SignedInSession>());
      expect((current as SignedInSession).account.username, 'asha');
      expect(state().step, SignInStep.phone, reason: 'the flow resets after success');
    });

    test('a wrong code and an expired code are inline; no request reaches verify', () async {
      h.backend.existingAccount();
      await toCode();
      h.verifier.confirmFailure = PhoneVerificationFailureKind.invalidCode;
      await controller().submitCode('000000');
      expect(state().error, SignInText.wrongCode);
      h.verifier.confirmFailure = PhoneVerificationFailureKind.codeExpired;
      await controller().submitCode('000000');
      expect(state().error, SignInText.expiredCode);
      expect(h.backend.to('/v1/auth/verify'), isEmpty);
      expect(session(), isA<SignedOut>());
    });

    test('too many code attempts', () async {
      h.backend.existingAccount();
      await toCode();
      h.verifier.confirmFailure = PhoneVerificationFailureKind.tooManyRequests;
      await controller().submitCode('000000');
      expect(state().error, SignInText.tooManyLater);
    });

    test('the backend refusing the code is generic and grants nothing', () async {
      h.backend
        ..on('/v1/auth/start', (_) => ok({'nonce': 'nonce-1', 'expires_in_seconds': 600}))
        ..on('/v1/auth/verify', (_) => err(401, 'UNAUTHENTICATED'));
      await toCode();
      await controller().submitCode('482913');
      expect(state().error, SignInText.codeNotAccepted);
      expect(session(), isA<SignedOut>());
      expect(h.store.values.containsKey('session.access_token'), isFalse);
    });

    test('resend waits for the timer, then sends a fresh nonce and code', () async {
      h.backend.existingAccount();
      await toCode();
      await controller().resendCode();
      expect(h.backend.to('/v1/auth/start'), hasLength(1));
      h.advance(SignInController.resendDelay);
      await controller().resendCode();
      expect(h.backend.to('/v1/auth/start'), hasLength(2));
      expect(h.verifier.sentTo, hasLength(2));
      expect(state().codesSent, 2, reason: 'each new code starts an empty code field');
    });

    test('change number returns to the phone step and forgets the code session', () async {
      h.backend.existingAccount();
      await toCode();
      controller().changeNumber();
      expect(state().step, SignInStep.phone);
      await controller().submitCode('482913');
      expect(h.backend.to('/v1/auth/verify'), isEmpty);
    });
  });

  group('a number with no account (D-143: the app only signs in)', () {
    test('refused before any SMS, with the website message; no code is requested', () async {
      h.backend.on('/v1/auth/start', (_) => err(404, 'PHONE_NOT_REGISTERED'));
      await settle();
      await controller().submitPhone('9876543210');
      expect(state().step, SignInStep.phone);
      expect(state().error, SignInText.notRegistered);
      expect(state().busy, isFalse);
      expect(h.verifier.sentTo, isEmpty, reason: 'no SMS for a number without an account');
      expect(session(), isA<SignedOut>());
    });

    test('a verify refusal returns to the phone step with the same message', () async {
      h.backend
        ..on('/v1/auth/start', (_) => ok({'nonce': 'nonce-1', 'expires_in_seconds': 600}))
        ..on('/v1/auth/verify', (_) => err(404, 'PHONE_NOT_REGISTERED'));
      await settle();
      await controller().submitPhone('9876543210');
      await controller().submitCode('482913');
      expect(state().step, SignInStep.phone);
      expect(state().notice, SignInText.notRegistered);
      expect(session(), isA<SignedOut>());
    });

    test('an old server answer REGISTRATION_REQUIRED never shows a registration step', () async {
      h.backend
        ..on('/v1/auth/start', (_) => ok({'nonce': 'nonce-1', 'expires_in_seconds': 600}))
        ..on(
          '/v1/auth/verify',
          (_) =>
              ok({'outcome': 'REGISTRATION_REQUIRED', 'signup_ticket': 'st-ticket', 'signup_ticket_expires_in': 600}),
        );
      await settle();
      await controller().submitPhone('9876543210');
      await controller().submitCode('482913');
      expect(state().step, SignInStep.phone);
      expect(state().notice, SignInText.notRegistered);
      expect(h.backend.to('/v1/auth/register'), isEmpty);
      expect(session(), isA<SignedOut>());
    });

    test('the message is professional and points to the website', () {
      expect(SignInText.notRegistered, contains('register on the STrading website'));
      expect(SignInText.notRegistered, isNot(contains('admin')));
    });
  });

  test('nothing secret reaches the logs during a whole sign-in', () async {
    h.backend.existingAccount();
    await settle();
    await controller().submitPhone('9876543210');
    await controller().submitCode('482913');
    final all = h.logs.join('\n');
    for (final secret in [
      '9876543210',
      'nonce-1',
      'firebase-id-token',
      'access-1',
      'refresh-1',
      'stub-pass',
      '482913',
    ]) {
      expect(all, isNot(contains(secret)));
    }
  });
}
