/// Firebase phone OTP and Google sign-in (owner D-082 items 2 and 4). The app only obtains Firebase
/// ID tokens; the backend verifies them and decides whether they match the trusted account.
///
/// **Local builds** use the Firebase Auth emulator, whose tokens are unsigned and refused outside
/// local and test by the backend's settings. The local Google path signs in with the emulator's
/// documented test credential and exists only in debug builds of the local environment.
/// **Cloud builds** (D-127) use the real Firebase project with explicit options (no
/// generated Firebase JSON file, initialised once). The Google factor is a fresh, interactive Google
/// sign-in through Android's Credential Manager (audience: the web OAuth client IAP uses); that
/// Google ID token signs in to Firebase for the factor and also becomes the IAP token, so one
/// account choice serves both layers and the backend can check they are the same account.
library;

import 'dart:async';
import 'dart:convert';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/foundation.dart';

import 'config.dart';
import 'iap.dart';

class IdentityFailure implements Exception {
  const IdentityFailure(this.message);

  final String message;
}

abstract interface class PhoneChallenge {
  Future<String> confirm(String code);
}

class LocalGoogleAccount {
  const LocalGoogleAccount(this.subject, this.email);

  /// The local test build has no real Google: the account's ID is made from its Gmail address,
  /// so only the address is asked for, as Google's own account picker would show it.
  LocalGoogleAccount.fromEmail(String email)
    : this('local:${email.trim().toLowerCase()}', email.trim().toLowerCase());

  final String subject;
  final String email;
}

abstract interface class IdentityProviders {
  bool get localGoogle;

  Future<PhoneChallenge> sendPhoneCode(String phoneE164);

  /// A Firebase ID token for Google. [local] is used only by the debug local path.
  Future<String> googleIdToken({LocalGoogleAccount? local});
}

class FirebaseIdentity implements IdentityProviders {
  FirebaseIdentity._(this._auth, this._config, [this._iap]);

  final FirebaseAuth _auth;
  final AppConfig _config;
  final IapTokens? _iap;

  static const FirebaseOptions _localOptions = FirebaseOptions(
    apiKey: 'demo-api-key',
    appId: '1:000000000000:android:0000000000000001',
    messagingSenderId: '000000000000',
    projectId: 'demo-strading',
  );

  /// The real project for cloud builds, the emulator for local ones; anything else fails here
  /// rather than falling back to anything.
  static Future<FirebaseIdentity> connect(AppConfig config, {IapTokens? iap}) async {
    final firebase = config.firebase;
    if (firebase != null) {
      if (iap == null) throw const IdentityFailure('Sign-in is not configured for this build.');
      final app = await Firebase.initializeApp(
        name: 'super-admin',
        options: FirebaseOptions(
          apiKey: firebase.apiKey,
          appId: firebase.appId,
          messagingSenderId: firebase.senderId,
          projectId: firebase.projectId,
        ),
      );
      return FirebaseIdentity._(FirebaseAuth.instanceFor(app: app), config, iap);
    }
    final emulator = config.emulator;
    if (emulator == null) {
      throw const IdentityFailure('Sign-in is not configured for this build.');
    }
    final app = await Firebase.initializeApp(name: 'super-admin', options: _localOptions);
    final auth = FirebaseAuth.instanceFor(app: app);
    await auth.useAuthEmulator(emulator.host, emulator.port, automaticHostMapping: false);
    await auth.setSettings(appVerificationDisabledForTesting: true);
    return FirebaseIdentity._(auth, config);
  }

  @override
  bool get localGoogle => _config.usesLocalIdentity;

  @override
  Future<PhoneChallenge> sendPhoneCode(String phoneE164) {
    final completer = Completer<PhoneChallenge>();
    unawaited(
      _auth
          .verifyPhoneNumber(
            phoneNumber: phoneE164,
            verificationCompleted: (_) {},
            verificationFailed: (_) {
              if (!completer.isCompleted) {
                completer.completeError(const IdentityFailure('The code could not be sent.'));
              }
            },
            codeSent: (verificationId, _) {
              if (!completer.isCompleted) {
                completer.complete(_FirebaseChallenge(_auth, verificationId));
              }
            },
            codeAutoRetrievalTimeout: (_) {},
          )
          .catchError((Object _) {
            if (!completer.isCompleted) {
              completer.completeError(const IdentityFailure('The code could not be sent.'));
            }
          }),
    );
    return completer.future;
  }

  @override
  Future<String> googleIdToken({LocalGoogleAccount? local}) async {
    try {
      final UserCredential result;
      if (localGoogle && kDebugMode) {
        if (local == null) throw const IdentityFailure('Enter the local test account.');
        result = await _auth.signInWithCredential(
          GoogleAuthProvider.credential(
            idToken: jsonEncode({
              'sub': local.subject,
              'email': local.email,
              'email_verified': true,
            }),
          ),
        );
      } else {
        final iap = _iap;
        if (iap == null) throw const IdentityFailure('Google sign-in did not finish.');
        // A fresh account choice for the factor; IAP then carries the same account.
        final google = await iap.interactive();
        result = await _auth.signInWithCredential(GoogleAuthProvider.credential(idToken: google));
      }
      final token = await result.user?.getIdToken();
      if (token == null || token.isEmpty) {
        throw const IdentityFailure('Google sign-in did not finish.');
      }
      return token;
    } on IdentityFailure {
      rethrow;
    } on Object {
      throw const IdentityFailure('Google sign-in did not finish.');
    } finally {
      await _auth.signOut().catchError((Object _) {});
    }
  }
}

class _FirebaseChallenge implements PhoneChallenge {
  _FirebaseChallenge(this._auth, this._verificationId);

  final FirebaseAuth _auth;
  final String _verificationId;

  @override
  Future<String> confirm(String code) async {
    try {
      final result = await _auth.signInWithCredential(
        PhoneAuthProvider.credential(verificationId: _verificationId, smsCode: code),
      );
      final token = await result.user?.getIdToken();
      if (token == null || token.isEmpty) throw const IdentityFailure('That code did not work.');
      return token;
    } on IdentityFailure {
      rethrow;
    } on Object {
      throw const IdentityFailure('That code did not work.');
    } finally {
      // The backend owns the session (D-005); no Firebase session is kept.
      await _auth.signOut().catchError((Object _) {});
    }
  }
}
