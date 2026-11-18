/// Fixture accounts for the end-to-end tests (owner D-143, 2026-11-18).
///
/// The app only signs in: new members register on the STrading website. The local stack
/// switches app registration on for fixtures only (refused outside local and test), so these
/// tests create their account through the API, exactly like the local seed script, and then
/// sign in through the app's own controllers as an existing member.
library;

import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:http/http.dart' as http;

const _integrity = {'X-Integrity-Token': 'stub-pass', 'content-type': 'application/json'};

/// Creates the account for `+91<national>` with `username`; fails the test on any refusal.
Future<void> createFixtureAccount({
  required String api,
  required String emulator,
  required String project,
  required String national,
  required String username,
}) async {
  final phone = '+91$national';
  final installation = _uuid();
  final client = {'installation_id': installation, 'platform': 'ANDROID', 'app_version': '1.0.0'};

  final start = await http.post(
    Uri.parse('$api/v1/auth/start'),
    headers: _integrity,
    body: jsonEncode({'phone': phone}),
  );
  _expect(start, 200, 'start');
  final nonce = _data(start)['nonce']! as String;

  final sent = await http.post(
    Uri.parse('$emulator/identitytoolkit.googleapis.com/v1/accounts:sendVerificationCode?key=demo-api-key'),
    headers: {'content-type': 'application/json'},
    body: jsonEncode({'phoneNumber': phone}),
  );
  final session = (jsonDecode(sent.body) as Map<String, Object?>)['sessionInfo']! as String;
  final codes = await http.get(Uri.parse('$emulator/emulator/v1/projects/$project/verificationCodes'));
  final list = (jsonDecode(codes.body) as Map<String, Object?>)['verificationCodes']! as List<Object?>;
  final code = list.cast<Map<String, Object?>>().lastWhere((c) => c['phoneNumber'] == phone)['code']! as String;
  final signedIn = await http.post(
    Uri.parse('$emulator/identitytoolkit.googleapis.com/v1/accounts:signInWithPhoneNumber?key=demo-api-key'),
    headers: {'content-type': 'application/json'},
    body: jsonEncode({'sessionInfo': session, 'code': code}),
  );
  final idToken = (jsonDecode(signedIn.body) as Map<String, Object?>)['idToken']! as String;

  final verify = await http.post(
    Uri.parse('$api/v1/auth/verify'),
    headers: _integrity,
    body: jsonEncode({'firebase_id_token': idToken, 'nonce': nonce, 'client': client}),
  );
  _expect(verify, 200, 'verify');
  final ticket = _data(verify)['signup_ticket']! as String;
  final register = await http.post(
    Uri.parse('$api/v1/auth/register'),
    headers: _integrity,
    body: jsonEncode({'signup_ticket': ticket, 'username': username, 'client': client}),
  );
  _expect(register, 201, 'register (is STRADING_APP_REGISTRATION_ENABLED on in the local stack?)');
}

Map<String, Object?> _data(http.Response response) =>
    (jsonDecode(response.body) as Map<String, Object?>)['data']! as Map<String, Object?>;

void _expect(http.Response response, int status, String step) {
  if (response.statusCode != status) {
    throw HttpException('fixture account: $step returned ${response.statusCode}: ${response.body}');
  }
}

String _uuid() {
  final random = Random.secure();
  final bytes = List<int>.generate(16, (_) => random.nextInt(256));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  final hex = bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
  return '${hex.substring(0, 8)}-${hex.substring(8, 12)}-${hex.substring(12, 16)}-'
      '${hex.substring(16, 20)}-${hex.substring(20)}';
}
