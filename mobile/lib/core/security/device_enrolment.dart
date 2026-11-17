/// Device key enrolment (owner decision D-139): challenge, hardware key generation and
/// registration of the attestation chain with the backend.
///
/// Runs at start and whenever the server answers `INTEGRITY_CHECK_FAILED` with
/// `reason: DEVICE_KEY_REQUIRED` (no key, expired, revoked). A registration the server
/// refuses (`ATTESTATION_REJECTED`: unlocked bootloader, no hardware attestation, wrong
/// signing key…) is final for this install: there is no software fallback, the app shows
/// "this device can't be verified" and never retries in a loop.
library;

import 'dart:convert';
import 'dart:typed_data';

import '../logging/app_logger.dart';
import '../network/api_client.dart';
import '../network/api_failure.dart';
import '../network/api_paths.dart';
import 'device_key.dart';

enum EnrolmentOutcome {
  /// A key is registered (new or already present and still accepted).
  enrolled,

  /// The server refused this device's attestation; nothing more to try.
  refused,

  /// Network, timeout or server unavailability: try again later.
  unavailable,
}

class DeviceEnrolment {
  DeviceEnrolment({
    required ApiClient api,
    required DeviceKeySigner signer,
    required Future<String> Function() installationId,
    required AppLogger logger,
  }) : _api = api,
       _signer = signer,
       _installationId = installationId,
       _logger = logger;

  final ApiClient _api;
  final DeviceKeySigner _signer;
  final Future<String> Function() _installationId;
  final AppLogger _logger;
  Future<EnrolmentOutcome>? _running;

  /// Generates and registers a new key. Concurrent callers share one run.
  Future<EnrolmentOutcome> enrol() => _running ??= _enrol().whenComplete(() => _running = null);

  Future<EnrolmentOutcome> _enrol() async {
    final installationId = await _installationId();
    try {
      final challenge = await _api.send(
        'POST',
        ApiPaths.deviceChallenge,
        body: {'installation_id': installationId},
        authenticated: false,
      );
      final encoded = challenge.object['challenge'];
      if (encoded is! String) throw const ApiFailure(kind: ApiFailureKind.protocol);
      final List<Uint8List> chain;
      try {
        chain = await _signer.generate(Uint8List.fromList(base64.decode(encoded)));
      } on DeviceKeyUnavailable catch (error) {
        _logger.warning('Device key generation failed (${error.code})');
        return EnrolmentOutcome.refused;
      }
      await _api.send(
        'POST',
        ApiPaths.deviceRegister,
        body: {
          'installation_id': installationId,
          'challenge': encoded,
          'chain': [for (final der in chain) base64.encode(der)],
        },
        authenticated: false,
      );
      _logger.info('Device key registered');
      return EnrolmentOutcome.enrolled;
    } on ApiFailure catch (failure) {
      if (failure.retryable || failure.kind == ApiFailureKind.rateLimited) {
        _logger.info('Device enrolment unavailable (${failure.kind.name})');
        return EnrolmentOutcome.unavailable;
      }
      _logger.warning('Device enrolment refused (${failure.code ?? failure.kind.name})');
      return EnrolmentOutcome.refused;
    }
  }
}
