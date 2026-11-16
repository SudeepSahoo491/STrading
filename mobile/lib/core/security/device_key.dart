/// The hardware-backed device key and its proof of possession (owner decision D-139).
///
/// The key is generated inside the Android Keystore (TEE or StrongBox) with a server
/// challenge and registered through `/v1/device/register`; the backend verifies the
/// attestation chain, never this app. Afterwards every sign-in, refresh and session
/// request carries two headers signed by that key:
///
/// * `X-Device-Key`: base64url(SHA-256(SubjectPublicKeyInfo)), the key ID the server
///   issued at registration.
/// * `X-Device-Proof`: `<unix seconds>.<jti>.<ECDSA P-256 / SHA-256 signature>` over
///   `"STrading-PoP-v1\n" + METHOD + "\n" + path + "\n" + sha256hex(body) + "\n" + ts +
///   "\n" + jti + "\n" + keyId` (exactly what the backend recomputes).
///
/// Nothing here is a secret: the private key never leaves the hardware.
library;

import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';

/// What the platform key can do. [PlatformDeviceKey] is the Android Keystore; tests use a fake.
abstract interface class DeviceKeySigner {
  /// The DER SubjectPublicKeyInfo of the current key, or null when none exists.
  Future<Uint8List?> publicKey();

  /// Generates a new attested key with [challenge]; returns the certificate chain (DER, leaf
  /// first). Replaces any previous key.
  Future<List<Uint8List>> generate(Uint8List challenge);

  /// ECDSA / SHA-256 over [message], DER encoded. Throws [DeviceKeyUnavailable] without a key.
  Future<Uint8List> sign(Uint8List message);

  Future<void> delete();
}

class DeviceKeyUnavailable implements Exception {
  const DeviceKeyUnavailable(this.code);

  final String code;

  @override
  String toString() => 'DeviceKeyUnavailable($code)';
}

class PlatformDeviceKey implements DeviceKeySigner {
  const PlatformDeviceKey([this._channel = const MethodChannel('com.strading.app/device_key')]);

  final MethodChannel _channel;

  @override
  Future<Uint8List?> publicKey() async {
    try {
      return await _channel.invokeMethod<Uint8List>('publicKey');
    } on PlatformException catch (error) {
      throw DeviceKeyUnavailable(error.code);
    } on MissingPluginException {
      return null;
    }
  }

  @override
  Future<List<Uint8List>> generate(Uint8List challenge) async {
    try {
      final chain = await _channel.invokeListMethod<Object?>('generate', {'challenge': challenge});
      return [for (final item in chain ?? const <Object?>[]) item! as Uint8List];
    } on PlatformException catch (error) {
      throw DeviceKeyUnavailable(error.code);
    } on MissingPluginException {
      throw const DeviceKeyUnavailable('UNSUPPORTED');
    }
  }

  @override
  Future<Uint8List> sign(Uint8List message) async {
    try {
      final signature = await _channel.invokeMethod<Uint8List>('sign', {'message': message});
      if (signature == null) throw const DeviceKeyUnavailable('NO_KEY');
      return signature;
    } on PlatformException catch (error) {
      throw DeviceKeyUnavailable(error.code);
    } on MissingPluginException {
      throw const DeviceKeyUnavailable('UNSUPPORTED');
    }
  }

  @override
  Future<void> delete() async {
    try {
      await _channel.invokeMethod<void>('delete');
    } on PlatformException catch (_) {
      // Nothing to keep: a key that cannot be deleted is replaced at the next enrolment.
    } on MissingPluginException {
      // No platform key support.
    }
  }
}

/// Builds the proof headers (SECURITY_MODEL §3.1, D-139).
class DeviceProof {
  DeviceProof(this._key, {Random? random, DateTime Function()? now})
    : _random = random ?? Random.secure(),
      _now = now ?? DateTime.now;

  static const String version = 'STrading-PoP-v1';
  static const String keyHeader = 'X-Device-Key';
  static const String proofHeader = 'X-Device-Proof';

  final DeviceKeySigner _key;
  final Random _random;
  final DateTime Function() _now;

  static String b64url(List<int> bytes) => base64Url.encode(bytes).replaceAll('=', '');

  static String keyIdOf(Uint8List spki) => b64url(sha256.convert(spki).bytes);

  /// The canonical message the key signs; public so tests and the backend agree byte for byte.
  static Uint8List canonical({
    required String method,
    required String path,
    required List<int> body,
    required int timestamp,
    required String jti,
    required String keyId,
  }) {
    final bodyDigest = sha256.convert(body).toString();
    return Uint8List.fromList(
      utf8.encode([version, method.toUpperCase(), path, bodyDigest, '$timestamp', jti, keyId].join('\n')),
    );
  }

  /// The current key's ID, or null when no key is enrolled.
  Future<String?> keyId() async {
    final spki = await _key.publicKey();
    return spki == null ? null : keyIdOf(spki);
  }

  /// Proof headers for one request, or an empty map when no key is enrolled.
  Future<Map<String, String>> headers({required String method, required String path, required List<int> body}) async {
    final keyId = await this.keyId();
    if (keyId == null) return const {};
    final timestamp = _now().toUtc().millisecondsSinceEpoch ~/ 1000;
    final jti = b64url(List<int>.generate(16, (_) => _random.nextInt(256)));
    final signature = await _key.sign(
      canonical(method: method, path: path, body: body, timestamp: timestamp, jti: jti, keyId: keyId),
    );
    return {keyHeader: keyId, proofHeader: '$timestamp.$jti.${b64url(signature)}'};
  }
}
