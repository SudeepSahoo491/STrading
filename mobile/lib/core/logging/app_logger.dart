/// Safe logging (SECURITY_MODEL §6; D-090). Logs go to the debug console only in
/// debug builds; release builds log nothing and the app has no analytics or remote
/// logging. Every message is redacted first: tokens, phone numbers, account numbers,
/// UTRs and e-mail addresses never reach a log line. Request and response bodies and
/// headers are never logged.
library;

import 'package:flutter/foundation.dart';

enum LogLevel { debug, info, warning, error }

typedef LogSink = void Function(String line);

class AppLogger {
  AppLogger({LogSink? sink, bool? enabled}) : _sink = sink ?? debugPrint, _enabled = enabled ?? kDebugMode;

  final LogSink _sink;
  final bool _enabled;

  void debug(String message) => _log(LogLevel.debug, message);

  void info(String message) => _log(LogLevel.info, message);

  void warning(String message) => _log(LogLevel.warning, message);

  /// Errors are logged by type and redacted message only; stack traces stay in the
  /// debug console and are never shown to users.
  void error(String message, [Object? error]) {
    final suffix = error == null ? '' : ' (${error.runtimeType})';
    _log(LogLevel.error, '$message$suffix');
  }

  void _log(LogLevel level, String message) {
    if (!_enabled) return;
    _sink('[${level.name}] ${redact(message)}');
  }

  static final List<(RegExp, String Function(Match))> _rules = [
    // Authorization headers and bearer tokens.
    (RegExp(r'bearer\s+[A-Za-z0-9\-._~+/]+=*', caseSensitive: false), (_) => 'Bearer [redacted]'),
    // JWT-like tokens.
    (RegExp(r'eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+'), (_) => '[redacted-token]'),
    // key=value pairs for sensitive names.
    (
      RegExp(
        r'\b(access_token|refresh_token|token|password|otp|signup_ticket|firebase_id_token|'
        r'idempotency-key|x-integrity-token)\b(\s*[:=]\s*)("?)[^\s",&]+',
        caseSensitive: false,
      ),
      (m) => '${m[1]}${m[2]}${m[3]}[redacted]',
    ),
    // E-mail addresses.
    (RegExp(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}'), (_) => '[redacted-email]'),
    // Long digit runs (phones, account numbers, UTRs): keep only the last 4.
    (
      RegExp(r'\+?\d[\d \-]{7,}\d'),
      (m) {
        final digits = m[0]!.replaceAll(RegExp(r'\D'), '');
        return digits.length < 8 ? m[0]! : '••••${digits.substring(digits.length - 4)}';
      },
    ),
  ];

  /// Masks secrets and personal data in [input].
  static String redact(String input) {
    var output = input;
    for (final (pattern, replace) in _rules) {
      output = output.replaceAllMapped(pattern, replace);
    }
    return output;
  }
}
