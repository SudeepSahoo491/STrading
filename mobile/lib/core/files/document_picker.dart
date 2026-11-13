/// Choosing a file to upload (UI_SPEC §7 step 3, screen spec §6.2 and §6.5; state spec §6
/// "Selecting"). Android's system document picker (Storage Access Framework) lets the user
/// choose one file; the app needs no storage permission. The chosen file is copied into
/// the app's private cache so it can be streamed to the signed upload URL, and the copy is
/// deleted after the upload ([DocumentPicker.discard]) or when the next file is chosen.
///
/// The type filter is only a convenience for the picker: the server checks the file
/// name's extension, the declared type, the content and the codecs (D-067).
library;

import 'dart:io';

import 'package:flutter/services.dart';

/// One chosen file in the app's private cache.
class PickedFile {
  const PickedFile({required this.path, required this.name, required this.sizeBytes, required this.contentType});

  /// Path of the private copy (never logged).
  final String path;

  /// The display name the user saw; its extension is sent to the server (D-067).
  final String name;
  final int sizeBytes;

  /// The type Android reports for the file, lower case (for example `image/png`).
  final String contentType;

  @override
  String toString() => 'PickedFile([redacted], $sizeBytes bytes, $contentType)';
}

enum DocumentPickFailureKind {
  /// Larger than the limit the caller passed; nothing was kept.
  tooLarge,

  /// The file could not be read.
  unreadable,
}

class DocumentPickFailure implements Exception {
  const DocumentPickFailure(this.kind);

  final DocumentPickFailureKind kind;

  @override
  String toString() => 'DocumentPickFailure(${kind.name})';
}

abstract interface class DocumentPicker {
  /// Opens the system picker filtered to [mimeTypes]. Null when the user cancels.
  /// Throws [DocumentPickFailure] for a file over [maxBytes] or one that cannot be read.
  Future<PickedFile?> pick({required List<String> mimeTypes, required int maxBytes});

  /// Deletes the private copy of [file].
  Future<void> discard(PickedFile file);
}

class PlatformDocumentPicker implements DocumentPicker {
  PlatformDocumentPicker({MethodChannel? channel}) : _channel = channel ?? const MethodChannel(channelName);

  static const String channelName = 'com.strading.app/files';

  final MethodChannel _channel;

  @override
  Future<PickedFile?> pick({required List<String> mimeTypes, required int maxBytes}) async {
    final Map<Object?, Object?>? result;
    try {
      result = await _channel.invokeMapMethod<Object?, Object?>('pickDocument', {
        'mimeTypes': mimeTypes,
        'maxBytes': maxBytes,
      });
    } on PlatformException catch (error) {
      throw DocumentPickFailure(
        error.code == 'TOO_LARGE' ? DocumentPickFailureKind.tooLarge : DocumentPickFailureKind.unreadable,
      );
    }
    if (result == null) return null;
    final path = result['path'];
    final name = result['name'];
    final size = result['size'];
    final type = result['mimeType'];
    if (path is! String || name is! String || size is! int || type is! String || size <= 0) {
      throw const DocumentPickFailure(DocumentPickFailureKind.unreadable);
    }
    return PickedFile(path: path, name: name, sizeBytes: size, contentType: type.toLowerCase());
  }

  @override
  Future<void> discard(PickedFile file) async {
    try {
      await File(file.path).delete();
    } on FileSystemException {
      // Already gone; the cache directory is also cleared before the next pick.
    }
  }
}
