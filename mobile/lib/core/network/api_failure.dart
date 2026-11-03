/// Typed failures for the consumer API envelope `{success, data|error, request_id}`
/// (API_CONTRACT §1). The app shows the server's safe message or a generic one; it
/// never shows stack traces, SQL or fraud internals, and it never decides a business
/// outcome from a failure on its own.
library;

/// What kind of failure happened, independent of the screen.
enum ApiFailureKind {
  /// No connection, DNS or socket failure.
  network,

  /// The request did not finish in time.
  timeout,

  /// The response was not the expected envelope.
  protocol,
  unauthenticated,
  sessionRevoked,
  stepUpRequired,
  integrityFailed,
  termsNotAccepted,
  accountRestricted,
  forbidden,
  notFound,
  validation,
  rateLimited,
  idempotencyKeyReused,
  conflict,
  payloadTooLarge,
  maintenance,
  serviceUnavailable,

  /// A known business error code from the contract (for example
  /// `PRICE_LIMIT_EXCEEDED`); the screen reads [ApiFailure.code].
  business,

  /// Any other server failure.
  server,
}

/// One field-level validation detail (`error.details: [{loc, type}]`).
class ValidationDetail {
  const ValidationDetail({required this.loc, required this.type});

  final String loc;
  final String type;
}

class ApiFailure implements Exception {
  const ApiFailure({
    required this.kind,
    this.code,
    this.message,
    this.statusCode,
    this.requestId,
    this.retryAfter,
    this.details = const [],
    this.extra = const {},
  });

  final ApiFailureKind kind;

  /// The server's error code, when there is one.
  final String? code;

  /// The server's safe, user-facing message (already free of internals).
  final String? message;
  final int? statusCode;
  final String? requestId;

  /// From `error.retry_after_seconds` or the `Retry-After` header on 429.
  final Duration? retryAfter;
  final List<ValidationDetail> details;

  /// Extra documented fields on the error, for example `max_allowed`.
  final Map<String, Object?> extra;

  /// Failures that a retry may fix (with the same idempotency key for mutations).
  bool get retryable =>
      kind == ApiFailureKind.network || kind == ApiFailureKind.timeout || kind == ApiFailureKind.serviceUnavailable;

  @override
  String toString() =>
      'ApiFailure(${kind.name}${code == null ? '' : ', $code'}${statusCode == null ? '' : ', $statusCode'})';
}

/// Maps the contract's error codes (API_CONTRACT §1 "Error codes") to kinds.
/// Codes not listed here keep their code with [ApiFailureKind.business] (4xx) or
/// [ApiFailureKind.server] (5xx).
const Map<String, ApiFailureKind> kErrorCodeKinds = {
  'UNAUTHENTICATED': ApiFailureKind.unauthenticated,
  'SESSION_REVOKED': ApiFailureKind.sessionRevoked,
  'STEP_UP_REQUIRED': ApiFailureKind.stepUpRequired,
  'INTEGRITY_CHECK_FAILED': ApiFailureKind.integrityFailed,
  'TERMS_NOT_ACCEPTED': ApiFailureKind.termsNotAccepted,
  'ACCOUNT_RESTRICTED': ApiFailureKind.accountRestricted,
  'BEHAVIOUR_RESTRICTED': ApiFailureKind.accountRestricted,
  'FORBIDDEN': ApiFailureKind.forbidden,
  'NOT_FOUND': ApiFailureKind.notFound,
  'VALIDATION_ERROR': ApiFailureKind.validation,
  'RATE_LIMITED': ApiFailureKind.rateLimited,
  'IDEMPOTENCY_KEY_REUSED': ApiFailureKind.idempotencyKeyReused,
  'CONFLICT_STATE': ApiFailureKind.conflict,
  'PAYLOAD_TOO_LARGE': ApiFailureKind.payloadTooLarge,
  'MAINTENANCE_MODE': ApiFailureKind.maintenance,
  'SERVICE_UNAVAILABLE': ApiFailureKind.serviceUnavailable,
  'INTERNAL_ERROR': ApiFailureKind.server,
  'METHOD_NOT_ALLOWED': ApiFailureKind.server,
};
