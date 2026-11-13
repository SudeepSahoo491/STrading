/// The statements the device key signs. They must match `staff/android.py` byte for byte.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

const String registerContext = 'strading-admin-device-register-v1';
const String refreshContext = 'strading-admin-refresh-v1';

String _hex(List<int> value) => sha256.convert(value).toString();

Uint8List registrationMessage(String flowToken, List<int> publicKey) => Uint8List.fromList(
  utf8.encode('$registerContext\n${_hex(utf8.encode(flowToken))}\n${_hex(publicKey)}'),
);

Uint8List refreshMessage({
  required String sessionId,
  required int generation,
  required String refreshToken,
  required String nonce,
}) => Uint8List.fromList(
  utf8.encode(
    '$refreshContext\n$sessionId\n$generation\n${_hex(utf8.encode(refreshToken))}\n$nonce',
  ),
);
