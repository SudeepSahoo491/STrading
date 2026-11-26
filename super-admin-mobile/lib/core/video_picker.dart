/// Choosing a tutorial video on this phone and sending it straight to storage (owner decision
/// D-155, change request #21). The system document picker copies the chosen MP4 into the app's
/// private cache; the file then goes to the short-lived signed upload link admin-api issued, so
/// it never passes through admin-api. The cached copy is deleted afterwards.
library;

import 'dart:io';

import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

class PickedVideo {
  const PickedVideo({required this.path, required this.name, required this.sizeBytes});

  final String path;
  final String name;
  final int sizeBytes;
}

class VideoTooLarge implements Exception {
  const VideoTooLarge();
}

abstract interface class VideoPicker {
  /// The chosen MP4, or null when the Super Admin cancelled.
  Future<PickedVideo?> pick({required int maxBytes});

  /// Deletes the cached copy.
  Future<void> discard(PickedVideo video);

  /// Sends the file with exactly the headers the signed link was made for; false on failure.
  Future<bool> upload(
    PickedVideo video,
    String url,
    Map<String, String> headers, {
    void Function(double)? progress,
  });
}

class ChannelVideoPicker implements VideoPicker {
  const ChannelVideoPicker();

  static const MethodChannel _channel = MethodChannel('com.strading.superadmin/files');

  @override
  Future<PickedVideo?> pick({required int maxBytes}) async {
    try {
      final data = await _channel.invokeMapMethod<String, Object?>('pickVideo', {
        'maxBytes': maxBytes,
      });
      if (data == null) return null;
      return PickedVideo(
        path: data['path']! as String,
        name: data['name']! as String,
        sizeBytes: (data['size']! as num).toInt(),
      );
    } on PlatformException catch (error) {
      if (error.code == 'TOO_LARGE') throw const VideoTooLarge();
      rethrow;
    }
  }

  @override
  Future<void> discard(PickedVideo video) async {
    try {
      await File(video.path).delete();
    } on FileSystemException {
      // Already gone; the cache folder is cleared on the next pick anyway.
    }
  }

  @override
  Future<bool> upload(
    PickedVideo video,
    String url,
    Map<String, String> headers, {
    void Function(double)? progress,
  }) async {
    final uri = Uri.parse(url);
    if (uri.scheme != 'https' &&
        !(uri.scheme == 'http' && (uri.host == '10.0.2.2' || uri.host == '127.0.0.1'))) {
      return false;
    }
    final client = http.Client();
    try {
      final request = http.StreamedRequest('PUT', uri)
        ..headers.addAll(headers)
        ..contentLength = video.sizeBytes;
      final response = client.send(request);
      var sent = 0;
      await for (final chunk in File(video.path).openRead()) {
        request.sink.add(chunk);
        sent += chunk.length;
        progress?.call(sent / video.sizeBytes);
      }
      await request.sink.close();
      final status = (await response.timeout(const Duration(minutes: 10))).statusCode;
      return status >= 200 && status < 300;
    } on Object {
      return false;
    } finally {
      client.close();
    }
  }
}
