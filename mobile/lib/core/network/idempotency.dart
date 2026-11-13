/// Idempotency keys for money, entitlement and evidence mutations (PDF §57;
/// API_CONTRACT §1). One user action gets one key; every retry of that action
/// re-sends the same key, so the server can return the stored response instead of
/// performing the action twice. A new action gets a new key.
library;

import 'dart:math';

import 'api_failure.dart';

/// A UUID v4 generated from a cryptographically secure source.
String newIdempotencyKey([Random? random]) {
  final rng = random ?? Random.secure();
  final bytes = List<int>.generate(16, (_) => rng.nextInt(256));
  bytes[6] = (bytes[6] & 0x0f) | 0x40; // version 4
  bytes[8] = (bytes[8] & 0x3f) | 0x80; // RFC 4122 variant
  String hex(int start, int end) => bytes.sublist(start, end).map((b) => b.toRadixString(16).padLeft(2, '0')).join();
  return '${hex(0, 4)}-${hex(4, 6)}-${hex(6, 8)}-${hex(8, 10)}-${hex(10, 16)}';
}

final RegExp _uuid = RegExp(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$');

bool isValidIdempotencyKey(String key) => _uuid.hasMatch(key);

/// Holds the key for one user action until it reaches a final answer.
///
/// Create it when the user starts the action (for example taps "Submit evidence"),
/// pass it to every attempt, and call [finish] once the server returned a final
/// result. Retrying after a network failure or timeout reuses [key].
class IdempotentAction {
  IdempotentAction({String? key}) : key = key ?? newIdempotencyKey() {
    if (!isValidIdempotencyKey(this.key)) {
      throw ArgumentError.value(this.key, 'key', 'must be a lower-case UUID');
    }
  }

  final String key;
  bool _finished = false;
  int _attempts = 0;

  bool get finished => _finished;

  int get attempts => _attempts;

  /// Called by the API client before each attempt.
  void markAttempt() {
    if (_finished) {
      throw StateError('This action already finished; a new action needs a new IdempotentAction.');
    }
    _attempts++;
  }

  /// The server gave a final answer (success or a non-retryable failure).
  void finish() => _finished = true;
}

/// One idempotency key per user action, re-sent on every retry of that action (state
/// spec §1 RETRY). A new action gets a new key once the previous one got a final
/// answer; a failed request never consumes its key on the server, so the step-up retry
/// and a network retry reuse it.
class ActionKey {
  String? _key;

  IdempotentAction next() => IdempotentAction(key: _key ??= newIdempotencyKey());

  /// Called after every answer: success or a failure a retry cannot fix ends the action.
  void settle([Object? failure]) {
    if (failure is ApiFailure && (failure.retryable || failure.kind == ApiFailureKind.stepUpRequired)) return;
    _key = null;
  }
}
