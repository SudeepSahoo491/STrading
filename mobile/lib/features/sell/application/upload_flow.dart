/// One file upload through the existing secure workflow (state spec §6): choose a file,
/// ask the server for a signed PUT, send the bytes with progress, then hand the upload
/// ID to the caller, which claims it (a product version, rights evidence or a QR
/// destination). The server's media pipeline decides whether the file is accepted; the
/// card shows "Checking file" until the server reports READY, REJECTED or FAILED.
library;

import 'dart:async';

import 'package:flutter/foundation.dart';

import '../../../core/files/document_picker.dart';
import '../../../core/files/file_uploader.dart';
import '../../../core/format/display_format.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/network/idempotency.dart';
import '../../../design/design.dart';
import '../../shared/status_display.dart';

/// Upload wording (state spec §6). Scanner internals are never shown (D-047 item 19).
abstract final class UploadText {
  static const String uploading = 'Uploading';

  /// Owner request #12 (2026-11-18): the check can take up to a minute when the file checker
  /// has to start, so the card says so instead of spinning silently.
  static const String checking = 'Checking file. This can take up to a minute.';
  static const String ready = 'Ready';
  static const String processingFailed = 'Processing failed. Try again';
  static const String uploadFailed = "The upload didn't finish. Check your connection and try again.";
  static const String tooLarge = 'The file is larger than the limit for this type. Choose a smaller file.';
  static const String unreadable = "This file can't be read. Choose another file.";
  static const String stillChecking = 'Still checking the file. You can come back to it later.';

  /// A server rejection reason in plain words.
  static String rejection(String? reason) => switch (reason) {
    'TYPE_NOT_ALLOWED' => "This file type isn't accepted here. Choose a file of an accepted type.",
    'TYPE_MISMATCH' ||
    'EXTENSION_MISMATCH' => "The file's content doesn't match its name or type. Choose another file.",
    'SIZE_EXCEEDED' => tooLarge,
    'EXECUTABLE_CONTENT' ||
    'POLYGLOT' ||
    'ARCHIVE_UNSAFE' ||
    'MALWARE_DETECTED' => "This file can't be accepted for safety reasons",
    'CORRUPT' => 'The file is damaged',
    'MISSING_OBJECT' => "The upload didn't arrive. Try again",
    _ => processingFailed,
  };
}

/// Asks the server for a signed PUT for [file] (one idempotency key per attempt).
typedef TicketIssuer = Future<UploadTicket> Function(PickedFile file, IdempotentAction action);

class UploadFlow extends ChangeNotifier {
  UploadFlow({
    required DocumentPicker picker,
    required FileUploader uploader,
    required TicketIssuer issueTicket,
    required this.mimeTypes,
    required this.maxBytes,
    DateTime Function()? clock,
  }) : _picker = picker,
       _uploader = uploader,
       _issueTicket = issueTicket,
       _clock = clock ?? DateTime.now;

  final DocumentPicker _picker;
  final FileUploader _uploader;
  final TicketIssuer _issueTicket;
  final DateTime Function() _clock;

  /// A picker convenience only; the server checks the type (D-067).
  final List<String> mimeTypes;
  final int maxBytes;

  EvidenceState state = EvidenceState.empty;
  PickedFile? file;
  double progress = 0;
  String? statusText;
  bool _disposed = false;
  String? _ticketKey;
  UploadTicket? _ticket;
  UploadCancellation? _cancellation;
  int _announced = 0;

  /// The upload ID of the last finished PUT, for the caller to claim.
  String? uploadedId;

  String? get fileName => file?.name;

  String? get sizeLabel => file == null ? null : formatFileSize(file!.sizeBytes);

  bool get busy => state == EvidenceState.uploading;

  /// The progress announcement for assistive technology (25 % steps, state spec §13).
  String? takeAnnouncement() {
    if (state != EvidenceState.uploading) return null;
    final step = (progress * 4).floor();
    if (step <= _announced || step == 0) return null;
    _announced = step;
    return step >= 4 ? 'Upload done' : 'Uploaded ${step * 25} percent';
  }

  void _set(EvidenceState next, {String? text, double? fraction}) {
    if (_disposed) return;
    state = next;
    statusText = text;
    if (fraction != null) progress = fraction;
    notifyListeners();
  }

  /// Opens the picker and uploads the chosen file. Returns the upload ID once the bytes
  /// arrived, or null (cancelled, refused or failed; the card shows why).
  Future<String?> pickAndUpload() async {
    final PickedFile? chosen;
    try {
      chosen = await _picker.pick(mimeTypes: mimeTypes, maxBytes: maxBytes);
    } on DocumentPickFailure catch (failure) {
      _set(
        EvidenceState.rejected,
        text: failure.kind == DocumentPickFailureKind.tooLarge ? UploadText.tooLarge : UploadText.unreadable,
      );
      return null;
    }
    if (chosen == null) return null;
    final previous = file;
    if (previous != null) unawaited(_picker.discard(previous));
    file = chosen;
    _ticket = null;
    _ticketKey = null;
    uploadedId = null;
    return _upload();
  }

  /// Retries the same file (the same ticket while it is valid, state spec §6).
  Future<String?> retry() => file == null ? pickAndUpload() : _upload();

  void cancel() => _cancellation?.cancel();

  Future<String?> _upload() async {
    final chosen = file!;
    _announced = 0;
    _set(EvidenceState.uploading, text: UploadText.uploading, fraction: 0);
    try {
      var ticket = _ticket;
      if (ticket == null || !ticket.isValidAt(_clock())) {
        _ticketKey ??= newIdempotencyKey();
        ticket = await _issueTicket(chosen, IdempotentAction(key: _ticketKey));
        _ticket = ticket;
      }
      final cancellation = _cancellation = UploadCancellation();
      await _uploader.put(
        ticket,
        chosen,
        cancellation: cancellation,
        onProgress: (fraction) {
          if (_disposed) return;
          progress = fraction;
          notifyListeners();
        },
      );
      uploadedId = ticket.uploadId;
      _set(EvidenceState.processing, text: UploadText.checking, fraction: 1);
      return ticket.uploadId;
    } on UploadFailure catch (failure) {
      switch (failure.kind) {
        case UploadFailureKind.cancelled:
          _set(EvidenceState.selected);
        case UploadFailureKind.refused:
          // The ticket may have expired: the next attempt asks for a new one.
          _ticket = null;
          _ticketKey = null;
          _set(EvidenceState.failed, text: UploadText.uploadFailed);
        case UploadFailureKind.network || UploadFailureKind.blocked:
          _set(EvidenceState.failed, text: UploadText.uploadFailed);
      }
      return null;
    } on ApiFailure catch (failure) {
      if (failure.code == 'UPLOAD_REJECTED') {
        _ticketKey = null;
        final reason = failure.extra['reason'];
        _set(EvidenceState.rejected, text: UploadText.rejection(reason is String ? reason : null));
      } else {
        if (!failure.retryable) _ticketKey = null;
        _set(EvidenceState.failed, text: FailureText.of(failure));
      }
      return null;
    }
  }

  /// The server's verdict on the claimed file.
  void serverStatus(String status, {String? reason}) {
    switch (status) {
      case 'READY' || 'CLEAN':
        _set(EvidenceState.ready, text: UploadText.ready);
      case 'REJECTED':
        _set(EvidenceState.rejected, text: UploadText.rejection(reason));
      case 'FAILED':
        _set(EvidenceState.failed, text: UploadText.processingFailed);
      default:
        _set(EvidenceState.processing, text: UploadText.checking);
    }
  }

  /// The claim after the PUT failed: the card shows the reason and the file can be
  /// chosen again.
  void claimFailed(String text) => _set(EvidenceState.failed, text: text);

  /// A caller-specific note, for example a QR image that is checked once it is saved.
  void note(EvidenceState next, String text) => _set(next, text: text);

  /// The checks are taking long; the server keeps the file and the screen can be left.
  void stillChecking() => _set(EvidenceState.processing, text: UploadText.stillChecking);

  @override
  void dispose() {
    _disposed = true;
    _cancellation?.cancel();
    final current = file;
    if (current != null) unawaited(_picker.discard(current));
    super.dispose();
  }
}
