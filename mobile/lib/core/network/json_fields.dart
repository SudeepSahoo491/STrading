/// Strict readers for response bodies. Every value shown comes from the server; a
/// missing or mistyped required field is a protocol failure, never a guessed default.
library;

import 'api_failure.dart';

Never malformedResponse() => throw const ApiFailure(kind: ApiFailureKind.protocol, message: 'Unexpected response.');

extension JsonFields on Map<String, Object?> {
  String str(String key) {
    final value = this[key];
    return value is String && value.isNotEmpty ? value : malformedResponse();
  }

  /// A string that may be empty or absent (for example a review without text).
  String? optStr(String key) {
    final value = this[key];
    if (value == null) return null;
    return value is String ? value : malformedResponse();
  }

  int integer(String key) {
    final value = this[key];
    return value is int ? value : malformedResponse();
  }

  int? optInt(String key) {
    final value = this[key];
    if (value == null) return null;
    return value is int ? value : malformedResponse();
  }

  bool flag(String key) {
    final value = this[key];
    return value is bool ? value : malformedResponse();
  }

  DateTime time(String key) => DateTime.tryParse(str(key)) ?? malformedResponse();

  DateTime? optTime(String key) {
    final value = optStr(key);
    return value == null ? null : (DateTime.tryParse(value) ?? malformedResponse());
  }

  Map<String, Object?> obj(String key) => asJsonObject(this[key]);

  List<Object?> list(String key) {
    final value = this[key];
    return value is List<Object?> ? value : malformedResponse();
  }
}

Map<String, Object?> asJsonObject(Object? value) => value is Map<String, Object?> ? value : malformedResponse();
