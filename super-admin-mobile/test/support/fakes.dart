import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:strading_super_admin/core/api_client.dart';
import 'package:strading_super_admin/core/identity.dart';
import 'package:strading_super_admin/core/platform_security.dart';

class FakeSecurity implements PlatformSecurity {
  final Map<String, String> sealed = {};
  final List<Uint8List> signed = [];
  bool secure = true;
  bool unlocks = true;
  int unlockCalls = 0;
  int keyDeletes = 0;
  String publicKey = base64.encode(List<int>.filled(91, 7));

  @override
  Future<bool> deviceSecure() async => secure;

  @override
  Future<bool> unlock() async {
    unlockCalls += 1;
    return unlocks;
  }

  @override
  Future<DeviceKeyInfo> deviceKey() async => DeviceKeyInfo(publicKey, 'STRONGBOX');

  @override
  Future<String> sign(Uint8List message) async {
    signed.add(message);
    return 'signature-${signed.length}';
  }

  @override
  Future<void> deleteDeviceKey() async {
    keyDeletes += 1;
    publicKey = base64.encode(List<int>.filled(91, 8));
  }

  @override
  Future<void> put(String name, String value) async => sealed[name] = value;

  @override
  Future<String?> get(String name) async => sealed[name];

  @override
  Future<void> delete(String name) async => sealed.remove(name);

  @override
  Future<List<String>> names() async => sealed.keys.toList();
}

class FakeIdentity implements IdentityProviders {
  bool phoneAsked = false;

  @override
  bool get localGoogle => false;

  @override
  Future<String> googleIdToken({LocalGoogleAccount? local}) async => 'google-id-token-value';

  @override
  Future<PhoneChallenge> sendPhoneCode(String phoneE164) async {
    phoneAsked = true;
    return _Challenge();
  }
}

class _Challenge implements PhoneChallenge {
  @override
  Future<String> confirm(String code) async => 'phone-id-token-value';
}

http.Response envelope(Object? data, {int status = 200}) => http.Response.bytes(
  utf8.encode(jsonEncode({'success': true, 'data': data, 'request_id': 'REQ-1'})),
  status,
  headers: {'content-type': 'application/json'},
);

http.Response failure(String code, int status) => http.Response.bytes(
  utf8.encode(
    jsonEncode({
      'success': false,
      'error': {'code': code, 'message': 'refused'},
      'request_id': 'REQ-2',
    }),
  ),
  status,
  headers: {'content-type': 'application/json'},
);

Map<String, dynamic> tokenBody({int generation = 1, String? access}) => {
  'session_id': 'ASN-AAAAAAAAAAAA',
  'generation': generation,
  'access_token': access ?? 'access-$generation',
  'refresh_token': 'refresh-$generation',
  'access_expires_at': '2030-01-01T00:10:00Z',
  'absolute_expires_at': '2030-01-01T12:00:00Z',
  'device_id': 'ADV-AAAAAAAAAAAA',
};

typedef Handler = Future<http.Response> Function(http.Request request);

ApiTransport transportWith(Handler handler) =>
    ApiTransport(Uri.parse('http://127.0.0.1:8001'), client: MockClient(handler));
