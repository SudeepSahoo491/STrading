/// Product previews (screen spec §4.1, §4.2). The server sends a short-lived signed
/// URL of the reduced preview (no watermark, Q-034). The app fetches it through its
/// own HTTP client (the same pinning policy as the API), only from a URL the build
/// configuration allows, only an image no larger than [maxPreviewBytes], keeps it in
/// memory only, and never logs the URL (it carries a signature). Anything else falls
/// back to the product-type tile.
library;

import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:http/http.dart' as http;

import '../../../core/providers.dart';
import '../../../design/design.dart';
import '../domain/product_type.dart';

const int maxPreviewBytes = 8 * 1024 * 1024;

/// The preview bytes for one signed URL, or null when it cannot be shown. Never
/// throws, so nothing retries in the background.
final previewBytesProvider = FutureProvider.autoDispose.family<Uint8List?, String>((ref, url) async {
  final uri = Uri.tryParse(url);
  if (uri == null || !ref.watch(appConfigProvider).allowsMediaUri(uri)) return null;
  // Keep the image while the user scrolls back within the URL's lifetime.
  final link = ref.keepAlive();
  final timer = Timer(const Duration(minutes: 2), link.close);
  ref.onDispose(timer.cancel);
  try {
    final streamed = await ref
        .watch(httpClientProvider)
        .send(http.Request('GET', uri))
        .timeout(const Duration(seconds: 20));
    final type = streamed.headers['content-type'] ?? '';
    final declared = streamed.contentLength;
    if (streamed.statusCode != 200 ||
        !type.startsWith('image/') ||
        type.contains('svg') ||
        declared == null ||
        declared > maxPreviewBytes) {
      return null;
    }
    final response = await http.Response.fromStream(streamed).timeout(const Duration(seconds: 20));
    final bytes = response.bodyBytes;
    return bytes.length > maxPreviewBytes ? null : bytes;
  } on Object {
    return null;
  }
});

class ListingPreview extends ConsumerWidget {
  const ListingPreview({required this.url, required this.productType, this.iconSize = 32, super.key});

  final String? url;
  final String productType;
  final double iconSize;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final tile = StProductTypeTile(icon: productTypeDisplay(productType).icon, iconSize: iconSize);
    final address = url;
    if (address == null) return tile;
    final bytes = ref.watch(previewBytesProvider(address)).value;
    if (bytes == null) return tile;
    return ExcludeSemantics(
      child: Image.memory(
        bytes,
        fit: BoxFit.cover,
        gaplessPlayback: true,
        errorBuilder: (context, error, stack) => tile,
      ),
    );
  }
}
