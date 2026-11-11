/// Firebase phone verification: the real DEV/STAGING Firebase project (D-127), or the local
/// Firebase Auth emulator (owner, D-092).
///
/// [FirebaseEmulatorSetup.connect] is the only way to create a provider, and it refuses
/// any environment outside local, test and dev ([AppConfig] already refuses an emulator
/// address there). The Firebase app uses the offline `demo-strading` project: the
/// values below are placeholders the emulator accepts, not credentials. No real
/// Firebase project, key or Google services configuration file exists in this phase (P12).
library;

import 'dart:async';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_core/firebase_core.dart';

import '../../../core/config/app_config.dart';
import 'phone_verifier.dart';

/// The real Firebase project (D-127): initialised once, with explicit options from the build
/// (no generated Firebase JSON file and no Firebase Gradle plugin). Phone numbers are verified by
/// Firebase with its normal app verification; nothing here weakens it.
abstract final class FirebaseProjectSetup {
  static Future<PhoneVerifier> connect(FirebaseProject project) async {
    final app = await Firebase.initializeApp(
      name: 'strading-auth',
      options: FirebaseOptions(
        apiKey: project.apiKey,
        appId: project.appId,
        messagingSenderId: project.senderId,
        projectId: project.projectId,
      ),
    );
    return FirebasePhoneVerifier(FirebaseAuth.instanceFor(app: app));
  }
}

abstract final class FirebaseEmulatorSetup {
  /// The offline demo project shared with the backend and the emulator container.
  static const String projectId = 'demo-strading';

  static const FirebaseOptions _demoOptions = FirebaseOptions(
    apiKey: 'demo-api-key',
    appId: '1:000000000000:android:0000000000000000',
    messagingSenderId: '000000000000',
    projectId: projectId,
  );

  /// Initializes Firebase for the emulator and returns the verifier, or the
  /// unavailable verifier when the build names no emulator.
  static Future<PhoneVerifier> connect(AppConfig config) async {
    final address = config.firebaseAuthEmulator;
    if (address == null) return const UnavailablePhoneVerifier();
    if (!config.environment.allowsFirebaseAuthEmulator) {
      throw StateError('The Firebase Auth emulator is allowed only in local, test and dev (D-092).');
    }
    final app = await Firebase.initializeApp(name: 'strading-auth-emulator', options: _demoOptions);
    final auth = FirebaseAuth.instanceFor(app: app);
    // The configured host is used as is: `10.0.2.2` for the Android emulator,
    // `127.0.0.1` for a USB phone through `adb reverse`. The plugin's automatic
    // mapping would rewrite 127.0.0.1 to 10.0.2.2, which a physical phone cannot reach.
    await auth.useAuthEmulator(address.host, address.port, automaticHostMapping: false);
    // The emulator sends no SMS and needs no app attestation; this setting exists
    // only on this development path.
    await auth.setSettings(appVerificationDisabledForTesting: true);
    return FirebasePhoneVerifier(auth);
  }
}

class FirebasePhoneVerifier implements PhoneVerifier {
  FirebasePhoneVerifier(this._auth);

  final FirebaseAuth _auth;

  @override
  Future<PhoneVerification> sendCode(String phoneE164, {PhoneVerification? resendOf}) {
    final completer = Completer<PhoneVerification>();
    final previous = resendOf is _FirebaseVerification ? resendOf : null;
    unawaited(
      _auth
          .verifyPhoneNumber(
            phoneNumber: phoneE164,
            forceResendingToken: previous?.resendToken,
            verificationCompleted: (_) {},
            verificationFailed: (error) {
              if (!completer.isCompleted) completer.completeError(mapFirebaseError(error));
            },
            codeSent: (verificationId, resendToken) {
              if (!completer.isCompleted) {
                completer.complete(_FirebaseVerification(_auth, verificationId, resendToken));
              }
            },
            codeAutoRetrievalTimeout: (_) {},
          )
          .catchError((Object error) {
            if (!completer.isCompleted) completer.completeError(mapFirebaseError(error));
          }),
    );
    return completer.future;
  }
}

class _FirebaseVerification implements PhoneVerification {
  _FirebaseVerification(this._auth, this._verificationId, this.resendToken);

  final FirebaseAuth _auth;
  final String _verificationId;
  final int? resendToken;

  @override
  Future<String> confirm(String code) async {
    try {
      final credential = PhoneAuthProvider.credential(verificationId: _verificationId, smsCode: code);
      final result = await _auth.signInWithCredential(credential);
      final token = await result.user?.getIdToken();
      if (token == null || token.isEmpty) {
        throw const PhoneVerificationFailure(PhoneVerificationFailureKind.failed);
      }
      return token;
    } on PhoneVerificationFailure {
      rethrow;
    } on Object catch (error) {
      throw mapFirebaseError(error);
    } finally {
      // The backend owns the session (D-005); no Firebase session is kept.
      await _auth.signOut().catchError((Object _) {});
    }
  }
}

/// Firebase error codes → the screen's failure kinds. Messages are never shown.
PhoneVerificationFailure mapFirebaseError(Object error) {
  final code = error is FirebaseException ? error.code : '';
  return PhoneVerificationFailure(switch (code) {
    'invalid-phone-number' || 'missing-phone-number' => PhoneVerificationFailureKind.invalidPhone,
    'invalid-verification-code' || 'missing-verification-code' => PhoneVerificationFailureKind.invalidCode,
    'session-expired' || 'code-expired' || 'invalid-verification-id' => PhoneVerificationFailureKind.codeExpired,
    'too-many-requests' => PhoneVerificationFailureKind.tooManyRequests,
    'network-request-failed' => PhoneVerificationFailureKind.network,
    _ => PhoneVerificationFailureKind.failed,
  });
}
