/// Attachments for a Customer Care ticket or message (UI_SPEC §9; D-078): up to five files
/// from the V1 allowlist, each sent through the existing signed-upload workflow
/// (`UploadFlow`, D-047/D-067). The type and size limits here only spare the user a
/// useless upload; the server's media pipeline re-checks type, content, codec and size,
/// scans and hashes every file, and the thread then shows its status. A file is bound to
/// the ticket only when the message is sent, so before that the card says so plainly.
library;

import 'package:flutter/foundation.dart';

import '../../../core/files/document_picker.dart';
import '../../../core/files/file_uploader.dart';
import '../../../design/design.dart';
import '../../sell/application/upload_flow.dart';
import '../data/support_models.dart';
import '../data/support_repository.dart';

abstract final class SupportFileHint {
  static const int _mib = 1024 * 1024;

  /// The D-078 limits per type.
  static const Map<String, int> limits = {
    'image/jpeg': 8 * _mib,
    'image/png': 8 * _mib,
    'image/webp': 8 * _mib,
    'image/svg+xml': 8 * _mib,
    'application/pdf': 15 * _mib,
    'video/mp4': 50 * _mib,
    'video/x-matroska': 50 * _mib,
    'audio/mpeg': 100 * _mib,
  };

  static List<String> get mimeTypes => limits.keys.toList(growable: false);

  /// The largest limit; the picker refuses anything bigger before copying it.
  static const int maxBytes = 100 * _mib;

  static const String text =
      'Up to 5 files · JPG, PNG, WebP or SVG up to 8 MB, PDF up to 15 MB, MP4 or MKV up to 50 MB, MP3 up to 100 MB';

  /// After the bytes arrived: the file is checked once the message is sent.
  static const String uploaded = 'Uploaded. It is checked after you send.';
}

/// Applies each type's own limit after the system picker (the picker takes one limit).
class LimitedDocumentPicker implements DocumentPicker {
  LimitedDocumentPicker(this._inner);

  final DocumentPicker _inner;

  @override
  Future<PickedFile?> pick({required List<String> mimeTypes, required int maxBytes}) async {
    final file = await _inner.pick(mimeTypes: mimeTypes, maxBytes: maxBytes);
    if (file == null) return null;
    final limit = SupportFileHint.limits[file.contentType];
    if (limit != null && file.sizeBytes > limit) {
      await _inner.discard(file);
      throw const DocumentPickFailure(DocumentPickFailureKind.tooLarge);
    }
    return file;
  }

  @override
  Future<void> discard(PickedFile file) => _inner.discard(file);
}

/// The files attached to one draft (a new ticket or a message), at most five.
class AttachmentTray extends ChangeNotifier {
  AttachmentTray({
    required DocumentPicker picker,
    required FileUploader uploader,
    required SupportRepository repository,
  }) : _picker = LimitedDocumentPicker(picker),
       _uploader = uploader,
       _repository = repository;

  final DocumentPicker _picker;
  final FileUploader _uploader;
  final SupportRepository _repository;
  final List<UploadFlow> _flows = [];
  bool _disposed = false;

  List<UploadFlow> get flows => List.unmodifiable(_flows);

  bool get isEmpty => _flows.isEmpty;

  bool get canAdd => _flows.length < SupportLimits.attachmentsMax;

  bool get uploading => _flows.any((f) => f.busy);

  /// Every file arrived (or there is none); failed or refused files must be retried or
  /// removed first, so nothing is silently left out of the message.
  bool get readyToSend => _flows.every((f) => f.uploadedId != null && !f.busy);

  List<String> get uploadIds => [for (final f in _flows) f.uploadedId!];

  /// Opens the picker and uploads the chosen file into a new card.
  Future<void> add() async {
    if (!canAdd) return;
    final flow = UploadFlow(
      picker: _picker,
      uploader: _uploader,
      mimeTypes: SupportFileHint.mimeTypes,
      maxBytes: SupportFileHint.maxBytes,
      issueTicket: (file, action) => _repository.attachmentUpload(
        fileName: file.name,
        contentType: file.contentType,
        sizeBytes: file.sizeBytes,
        action: action,
      ),
    );
    flow.addListener(_changed);
    _flows.add(flow);
    notifyListeners();
    final uploadId = await flow.pickAndUpload();
    if (_disposed) return;
    if (uploadId != null) {
      flow.note(EvidenceState.processing, SupportFileHint.uploaded);
    } else if (flow.state == EvidenceState.empty) {
      // The picker was closed without a choice: no card.
      remove(flow);
    }
  }

  Future<void> retry(UploadFlow flow) async {
    final uploadId = await flow.retry();
    if (!_disposed && uploadId != null) flow.note(EvidenceState.processing, SupportFileHint.uploaded);
  }

  void remove(UploadFlow flow) {
    if (!_flows.remove(flow)) return;
    flow
      ..removeListener(_changed)
      ..dispose();
    notifyListeners();
  }

  /// After the server accepted the message the files belong to it.
  void clear() {
    for (final flow in List.of(_flows)) {
      remove(flow);
    }
  }

  void _changed() {
    if (!_disposed) notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    for (final flow in _flows) {
      flow
        ..removeListener(_changed)
        ..dispose();
    }
    _flows.clear();
    super.dispose();
  }
}

/// Plain words for an attachment's server status (state spec §6).
String attachmentStatusText(SupportAttachment attachment) => switch (attachment.status) {
  AttachmentStatus.processing => UploadText.checking,
  AttachmentStatus.accepted => UploadText.ready,
  AttachmentStatus.rejected => UploadText.rejection(attachment.rejectionReason),
};
