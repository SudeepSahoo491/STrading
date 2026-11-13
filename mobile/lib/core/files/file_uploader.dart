/// Sends a chosen file to the server's short-lived signed upload URL (the existing
/// secure upload workflow, D-047/D-067): the server issues the ticket (`UploadOut`),
/// the app PUTs the bytes with exactly the headers the ticket names, and the server's
/// media pipeline then checks the file. Nothing here decides whether a file is
/// accepted: a finished PUT only means the bytes arrived in quarantine.
///
/// The signed URL carries a signature, so it is never logged or shown, and it is used
/// only when the build allows it (HTTPS, or cleartext to a local host in local/test,
/// like previews). The PUT goes through the app's own HTTP client (the same pinning
/// policy as the API).
library;

import 'dart:async';
import 'dart:io';

import 'package:http/http.dart' as http;

import '../config/app_config.dart';
import '../logging/app_logger.dart';
import '../network/json_fields.dart';
import 'document_picker.dart';

/// `UploadOut`: one signed PUT for one file.
class UploadTicket {
  const UploadTicket({
    required this.uploadId,
    required this.signedPutUrl,
    required this.requiredHeaders,
    required this.expiresAt,
  });

  factory UploadTicket.fromJson(Object? value) {
    final json = asJsonObject(value);
    if (json.str('method') != 'PUT') malformedResponse();
    final headers = <String, String>{};
    for (final entry in json.obj('required_headers').entries) {
      final header = entry.value;
      if (header is! String) malformedResponse();
      headers[entry.key] = header;
    }
    return UploadTicket(
      uploadId: json.str('upload_id'),
      signedPutUrl: json.str('signed_put_url'),
      requiredHeaders: headers,
      expiresAt: json.time('expires_at'),
    );
  }

  final String uploadId;

  /// Never logged or shown.
  final String signedPutUrl;
  final Map<String, String> requiredHeaders;
  final DateTime expiresAt;

  bool isValidAt(DateTime now) => now.isBefore(expiresAt.subtract(const Duration(seconds: 30)));

  @override
  String toString() => 'UploadTicket($uploadId, [redacted])';
}

enum UploadFailureKind {
  /// No connection or the transfer broke; the same ticket may be retried while valid.
  network,

  /// The storage refused the bytes (for example an expired ticket).
  refused,

  /// The build does not allow this URL.
  blocked,
  cancelled,
}

class UploadFailure implements Exception {
  const UploadFailure(this.kind);

  final UploadFailureKind kind;

  @override
  String toString() => 'UploadFailure(${kind.name})';
}

/// Lets the user stop a running upload (state spec §6: "cancel available").
class UploadCancellation {
  bool _cancelled = false;

  bool get isCancelled => _cancelled;

  void cancel() => _cancelled = true;
}

class FileUploader {
  FileUploader({required http.Client httpClient, required AppConfig config, required AppLogger logger})
    : _http = httpClient,
      _config = config,
      _logger = logger;

  final http.Client _http;
  final AppConfig _config;
  final AppLogger _logger;

  static const int _chunk = 64 * 1024;

  /// Streams [file] to the ticket's URL. [onProgress] receives 0..1.
  Future<void> put(
    UploadTicket ticket,
    PickedFile file, {
    void Function(double fraction)? onProgress,
    UploadCancellation? cancellation,
  }) async {
    final uri = Uri.tryParse(ticket.signedPutUrl);
    if (uri == null || !_config.allowsMediaUri(uri)) throw const UploadFailure(UploadFailureKind.blocked);
    final request = http.StreamedRequest('PUT', uri)
      ..headers.addAll(ticket.requiredHeaders)
      ..contentLength = file.sizeBytes;
    final sending = _http.send(request)
      // Observed below; this only keeps a failure after a cancelled pump from being
      // reported as unhandled.
      ..ignore();
    // Pump the file into the request; the response future is awaited afterwards.
    final pump = () async {
      var sent = 0;
      try {
        await for (final chunk in _chunks(File(file.path))) {
          if (cancellation?.isCancelled ?? false) throw const UploadFailure(UploadFailureKind.cancelled);
          request.sink.add(chunk);
          sent += chunk.length;
          onProgress?.call(file.sizeBytes == 0 ? 1 : sent / file.sizeBytes);
        }
        await request.sink.close();
      } on Object catch (error) {
        request.sink.addError(error);
        await request.sink.close();
        rethrow;
      }
    }();
    final http.StreamedResponse response;
    try {
      await pump;
      response = await sending.timeout(const Duration(minutes: 2));
      await response.stream.drain<void>();
    } on UploadFailure {
      _logger.info('upload cancelled');
      rethrow;
    } on TimeoutException {
      _logger.warning('upload timed out');
      throw const UploadFailure(UploadFailureKind.network);
    } on SocketException {
      _logger.warning('upload network failure');
      throw const UploadFailure(UploadFailureKind.network);
    } on http.ClientException {
      _logger.warning('upload network failure');
      throw const UploadFailure(UploadFailureKind.network);
    } on FileSystemException {
      _logger.warning('upload file unreadable');
      throw const UploadFailure(UploadFailureKind.network);
    }
    _logger.debug('upload ${ticket.uploadId} -> ${response.statusCode}');
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw const UploadFailure(UploadFailureKind.refused);
    }
  }

  Stream<List<int>> _chunks(File file) async* {
    final handle = await file.open();
    try {
      while (true) {
        final bytes = await handle.read(_chunk);
        if (bytes.isEmpty) break;
        yield bytes;
      }
    } finally {
      await handle.close();
    }
  }
}
