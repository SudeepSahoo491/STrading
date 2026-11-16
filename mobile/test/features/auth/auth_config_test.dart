import 'dart:io';

import 'package:firebase_core/firebase_core.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:strading/app/app_info.dart';
import 'package:strading/core/config/app_config.dart';
import 'package:strading/core/network/pinning.dart';
import 'package:strading/features/auth/data/auth_models.dart';
import 'package:strading/features/auth/data/firebase_phone_verifier.dart';
import 'package:strading/features/auth/data/phone_verifier.dart';
import 'package:strading/features/auth/domain/phone_number.dart';
import 'package:strading/features/auth/domain/username.dart';

const _pins = PinningPolicy(trustedCertificateAssets: ['pins/primary.pem', 'pins/backup.pem']);

void main() {
  group('Firebase Auth emulator configuration (D-092)', () {
    test('local, test and dev may name a local emulator', () {
      for (final env in ['local', 'test']) {
        final config = AppConfig.create(
          environment: env,
          apiBaseUrl: 'http://10.0.2.2:8000',
          firebaseAuthEmulator: '10.0.2.2:9099',
        );
        expect(config.firebaseAuthEmulator.toString(), '10.0.2.2:9099');
      }
      final dev = AppConfig.create(
        environment: 'dev',
        apiBaseUrl: 'https://api.example.test',
        firebaseAuthEmulator: '127.0.0.1:9099',
      );
      expect(dev.firebaseAuthEmulator?.port, 9099);
    });

    test('staging and production can never point at the emulator', () {
      for (final env in ['staging', 'prod']) {
        expect(
          () => AppConfig.create(
            environment: env,
            apiBaseUrl: 'https://api.example.test',
            pinning: _pins,
            firebaseAuthEmulator: '10.0.2.2:9099',
            cloudProjectNumber: '1059947366395',
          ),
          throwsA(isA<ConfigurationError>()),
        );
        final config = AppConfig.create(
          environment: env,
          apiBaseUrl: 'https://api.example.test',
          pinning: _pins,
          cloudProjectNumber: '1059947366395',
        );
        expect(config.firebaseAuthEmulator, isNull);
      }
    });

    test('a non-local or malformed emulator address is refused', () {
      for (final value in ['emulator.example.test:9099', '10.0.2.2', '10.0.2.2:0', 'localhost:99999', ':9099']) {
        expect(
          () => AppConfig.create(environment: 'local', apiBaseUrl: 'http://10.0.2.2:8000', firebaseAuthEmulator: value),
          throwsA(isA<ConfigurationError>()),
          reason: value,
        );
      }
    });

    test('without an emulator address there is no phone provider (fail closed)', () async {
      final config = AppConfig.create(
        environment: 'prod',
        apiBaseUrl: 'https://api.example.test',
        pinning: _pins,
        cloudProjectNumber: '1059947366395',
      );
      expect(await FirebaseEmulatorSetup.connect(config), isA<UnavailablePhoneVerifier>());
      await expectLater(
        const UnavailablePhoneVerifier().sendCode('+919876543210'),
        throwsA(
          isA<PhoneVerificationFailure>().having((f) => f.kind, 'kind', PhoneVerificationFailureKind.unavailable),
        ),
      );
    });

    test('the demo project is the offline one shared with the backend and emulator', () {
      expect(FirebaseEmulatorSetup.projectId, 'demo-strading');
      final compose = File('../compose.yaml').readAsStringSync();
      expect(compose, contains('STRADING_FIREBASE_PROJECT_ID: demo-strading'));
      final emulator = File('../infra/local/firebase-emulator/Dockerfile').readAsStringSync();
      expect(emulator, contains('--project", "demo-strading"'));
    });

    test('the emulator address is used exactly as configured (no plugin host rewriting)', () {
      // A USB phone reaches the emulator at 127.0.0.1 through adb reverse; the plugin's
      // default mapping to 10.0.2.2 only works on the Android emulator.
      final source = File('lib/features/auth/data/firebase_phone_verifier.dart').readAsStringSync();
      expect(source, contains('automaticHostMapping: false'));
      final device = File('config/local-device.json').readAsStringSync();
      expect(device, contains('"STRADING_FIREBASE_AUTH_EMULATOR": "127.0.0.1:9099"'));
      expect(device, contains('"STRADING_ENV": "local"'));
    });

    test('Firebase errors map to calm failure kinds', () {
      PhoneVerificationFailureKind kind(String code) =>
          mapFirebaseError(FirebaseException(plugin: 'auth', code: code)).kind;
      expect(kind('invalid-verification-code'), PhoneVerificationFailureKind.invalidCode);
      expect(kind('session-expired'), PhoneVerificationFailureKind.codeExpired);
      expect(kind('too-many-requests'), PhoneVerificationFailureKind.tooManyRequests);
      expect(kind('network-request-failed'), PhoneVerificationFailureKind.network);
      expect(kind('invalid-phone-number'), PhoneVerificationFailureKind.invalidPhone);
      expect(kind('internal-error'), PhoneVerificationFailureKind.failed);
    });
  });

  group('phone and username rules', () {
    test('Indian mobile input becomes E.164; only the last four digits are shown', () {
      expect(PhoneNumber.nationalDigits('98765 43210'), '9876543210');
      expect(PhoneNumber.nationalDigits('+91 98765-43210'), '9876543210');
      expect(PhoneNumber.nationalDigits('09876543210'), '9876543210');
      expect(PhoneNumber.nationalDigits('987654321'), isNull);
      expect(PhoneNumber.nationalDigits('+1 415 555 0100'), isNull);
      expect(PhoneNumber.toE164('9876543210'), '+919876543210');
      expect(PhoneNumber.masked('9876543210'), 'XXXXXX3210');
    });

    test('the phone field keeps digits and accepts a pasted +91 number', () {
      const formatter = PhoneInputFormatter();
      TextEditingValue apply(String text) =>
          formatter.formatEditUpdate(TextEditingValue.empty, TextEditingValue(text: text));
      expect(apply('98a76').text, '9876');
      expect(apply('+91 98765 43210').text, '9876543210');
      expect(apply('987654321099').text, '9876543210');
    });

    test('usernames follow D-043', () {
      for (final ok in ['asha', 'Asha_K', 'a12', 'A${'b' * 29}']) {
        expect(Username.isValid(ok), isTrue, reason: ok);
      }
      for (final bad in ['as', '9lives', '_asha', 'asha-k', 'a${'b' * 30}', 'ásha']) {
        expect(Username.isValid(bad), isFalse, reason: bad);
      }
    });
  });

  group('responses', () {
    test('a malformed sign-in answer is a protocol failure, never a session', () {
      expect(() => VerifyOutcome.fromJson({'outcome': 'SIGNED_IN'}), throwsA(anything));
      expect(() => VerifyOutcome.fromJson({'outcome': 'MAYBE'}), throwsA(anything));
      expect(() => Account.fromJson({'public_id': 'USR-1'}), throwsA(anything));
    });

    test('the sign-up ticket never prints', () {
      expect(const RegistrationRequired(signupTicket: 'st-secret').toString(), isNot(contains('st-secret')));
    });
  });

  test('client.app_version matches pubspec.yaml', () {
    final pubspec = File('pubspec.yaml').readAsStringSync();
    final version = RegExp(r'^version:\s*([0-9.]+)', multiLine: true).firstMatch(pubspec)!.group(1);
    expect(kAppVersion, version);
  });
}
