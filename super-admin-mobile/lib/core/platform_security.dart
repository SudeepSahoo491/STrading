/// The narrow bridge to the native security layer: the Keystore device key, the sealed store and
/// the local app lock (D-105 items 6, 8 and 9). A failure here never reveals why; the app treats
/// it as "sign in again".
library;

import 'package:flutter/services.dart';

class DeviceKeyInfo {
  const DeviceKeyInfo(this.publicKey, this.securityLevel);

  /// Base64 of the SubjectPublicKeyInfo. The private key never leaves the Keystore.
  final String publicKey;

  /// STRONGBOX, TEE, SOFTWARE or UNKNOWN: recorded by the server, never trusted by it.
  final String securityLevel;
}

abstract interface class PlatformSecurity {
  Future<bool> deviceSecure();

  /// The local lock: fingerprint or the screen lock. Proves nothing to the server.
  Future<bool> unlock();

  Future<DeviceKeyInfo> deviceKey();

  Future<String> sign(Uint8List message);

  Future<void> deleteDeviceKey();

  Future<void> put(String name, String value);

  Future<String?> get(String name);

  Future<void> delete(String name);

  Future<List<String>> names();
}

class ChannelPlatformSecurity implements PlatformSecurity {
  const ChannelPlatformSecurity();

  static const MethodChannel _channel = MethodChannel('com.strading.superadmin/security');

  @override
  Future<bool> deviceSecure() async => await _channel.invokeMethod<bool>('deviceSecure') ?? false;

  @override
  Future<bool> unlock() async => await _channel.invokeMethod<bool>('unlock') ?? false;

  @override
  Future<DeviceKeyInfo> deviceKey() async {
    final data = await _channel.invokeMapMethod<String, String>('deviceKey');
    if (data == null) throw StateError('no device key');
    return DeviceKeyInfo(data['publicKey'] ?? '', data['securityLevel'] ?? 'UNKNOWN');
  }

  @override
  Future<String> sign(Uint8List message) async {
    final signature = await _channel.invokeMethod<String>('sign', {'message': message});
    if (signature == null) throw StateError('no signature');
    return signature;
  }

  @override
  Future<void> deleteDeviceKey() => _channel.invokeMethod<void>('deleteDeviceKey');

  @override
  Future<void> put(String name, String value) =>
      _channel.invokeMethod<void>('put', {'name': name, 'value': value});

  @override
  Future<String?> get(String name) => _channel.invokeMethod<String>('get', {'name': name});

  @override
  Future<void> delete(String name) => _channel.invokeMethod<void>('delete', {'name': name});

  @override
  Future<List<String>> names() async =>
      await _channel.invokeListMethod<String>('names') ?? const [];
}
