/// The protected in-app viewers (screen spec §8.6, §8.7; D-019, D-071 as amended by D-099).
///
/// Every viewer is a dark ViewerScaffold under `FLAG_SECURE` ([SecureScreen]), which blocks
/// screenshots, screen recording and the recents preview while it is shown (a mitigation, not
/// a guarantee: a camera or a modified device can still capture the screen). Content comes from
/// memory only (the protected store, or the server for a certificate); there is no download,
/// share, save, print, cast, picture-in-picture or "open with" control anywhere.
///
/// * Photo: pinch and double-tap zoom, swipe between the item's photos.
/// * SVG: drawn from memory with `flutter_svg`; nothing is fetched.
/// * PDF / eBook: `pdfrx` renders from memory; text selection and Copy stay on (owner,
///   D-099); links never leave the app (a link to a page moves there; a web link does
///   nothing); the error banner is ours (no link out, no internals).
/// * Video / audio: the native player reads the protected store; it pauses when the app
///   leaves the foreground.
library;

import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_svg/flutter_svg.dart';
import 'package:material_symbols_icons/symbols.dart';
import 'package:pdfrx/pdfrx.dart';

import '../../../core/media/protected_player.dart';
import '../../../core/providers.dart';
import '../../../core/security/platform_security.dart';
import '../../../design/design.dart';

/// The kind of viewer a file needs, from its server-recorded type.
enum ViewerKind { photo, svg, pdf, video, audio, unsupported }

ViewerKind viewerKindOf(String mimeType) => switch (mimeType.toLowerCase()) {
  'image/jpeg' || 'image/png' || 'image/webp' => ViewerKind.photo,
  'image/svg+xml' => ViewerKind.svg,
  'application/pdf' => ViewerKind.pdf,
  final m when m.startsWith('video/') => ViewerKind.video,
  final m when m.startsWith('audio/') => ViewerKind.audio,
  _ => ViewerKind.unsupported,
};

abstract final class ViewerText {
  static const String protectedLabel = 'Protected';
  static const String unreadable = "This item can't be opened on this device.";
  static const String playbackFailed = "This can't be played right now.";
}

/// The dark, flat chrome of every protected viewer, under `FLAG_SECURE`.
class ViewerScaffold extends ConsumerStatefulWidget {
  const ViewerScaffold({required this.title, required this.child, this.footer, super.key});

  final String title;
  final Widget child;
  final Widget? footer;

  @override
  ConsumerState<ViewerScaffold> createState() => _ViewerScaffoldState();
}

class _ViewerScaffoldState extends ConsumerState<ViewerScaffold> {
  late final PlatformSecurity _security = ref.read(platformSecurityProvider);

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return SecureScreen(
      security: _security,
      child: Scaffold(
        backgroundColor: colors.viewerBackground,
        body: SafeArea(
          child: Column(
            children: [
              SizedBox(
                height: Sizes.topBar,
                child: Row(
                  children: [
                    const SizedBox(width: Space.s1),
                    Semantics(
                      container: true,
                      button: true,
                      label: 'Close',
                      excludeSemantics: true,
                      onTap: () => Navigator.of(context).maybePop(),
                      child: SizedBox.square(
                        dimension: Sizes.touch,
                        child: IconButton(
                          onPressed: () => Navigator.of(context).maybePop(),
                          icon: Icon(Symbols.close_rounded, color: colors.viewerText),
                        ),
                      ),
                    ),
                    Expanded(
                      child: Semantics(
                        header: true,
                        child: Text(
                          widget.title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: AppType.titleM.copyWith(color: colors.viewerText),
                        ),
                      ),
                    ),
                    Padding(
                      padding: const EdgeInsets.symmetric(horizontal: Space.s3),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(Symbols.verified_user_rounded, size: Sizes.iconXs, color: colors.viewerAccent),
                          const SizedBox(width: Space.s1),
                          Text(
                            ViewerText.protectedLabel,
                            style: AppType.labelM.copyWith(color: colors.viewerTextSecondary),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
              Expanded(child: widget.child),
              ?widget.footer,
            ],
          ),
        ),
      ),
    );
  }
}

class _ViewerMessage extends StatelessWidget {
  const _ViewerMessage(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(Space.s6),
        child: Semantics(
          container: true,
          liveRegion: true,
          child: Text(
            text,
            textAlign: TextAlign.center,
            style: AppType.bodyL.copyWith(color: colors.viewerText),
          ),
        ),
      ),
    );
  }
}

/// Photos of one item, decrypted on demand; decoded images are dropped on close.
class PhotoViewerPage extends StatefulWidget {
  const PhotoViewerPage({required this.title, required this.count, required this.load, super.key});

  final String title;
  final int count;
  final Future<Uint8List> Function(int position) load;

  @override
  State<PhotoViewerPage> createState() => _PhotoViewerPageState();
}

class _PhotoViewerPageState extends State<PhotoViewerPage> {
  int _page = 0;

  @override
  void dispose() {
    PaintingBinding.instance.imageCache
      ..clear()
      ..clearLiveImages();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return ViewerScaffold(
      title: widget.title,
      footer: widget.count > 1
          ? Padding(
              padding: const EdgeInsets.all(Space.s3),
              child: Text(
                '${_page + 1} / ${widget.count}',
                style: AppType.labelM.copyWith(color: colors.viewerTextSecondary),
              ),
            )
          : null,
      child: PageView.builder(
        itemCount: widget.count,
        onPageChanged: (page) => setState(() => _page = page),
        itemBuilder: (context, position) => FutureBuilder<Uint8List>(
          future: widget.load(position),
          builder: (context, snapshot) {
            if (snapshot.hasError) return const _ViewerMessage(ViewerText.unreadable);
            final bytes = snapshot.data;
            if (bytes == null) return const Center(child: CircularProgressIndicator());
            return Semantics(
              image: true,
              label: '${widget.title}, photo ${position + 1} of ${widget.count}',
              child: InteractiveViewer(
                minScale: 1,
                maxScale: 6,
                child: Center(child: Image.memory(bytes, gaplessPlayback: true, fit: BoxFit.contain)),
              ),
            );
          },
        ),
      ),
    );
  }
}

class SvgViewerPage extends StatelessWidget {
  const SvgViewerPage({required this.title, required this.bytes, super.key});

  final String title;
  final Uint8List bytes;

  @override
  Widget build(BuildContext context) => ViewerScaffold(
    title: title,
    child: Semantics(
      image: true,
      label: title,
      child: InteractiveViewer(
        minScale: 1,
        maxScale: 8,
        child: Center(
          child: SvgPicture.memory(
            bytes,
            fit: BoxFit.contain,
            placeholderBuilder: (_) => const Center(child: CircularProgressIndicator()),
            errorBuilder: (_, _, _) => const _ViewerMessage(ViewerText.unreadable),
          ),
        ),
      ),
    ),
  );
}

/// A PDF or eBook from memory, with text selection and Copy; links never leave the app.
class PdfViewerPage extends StatefulWidget {
  const PdfViewerPage({required this.title, required this.bytes, super.key});

  final String title;
  final Uint8List bytes;

  /// Exposed for tests: what a tap on a document link does.
  static Future<void> handleLink(PdfViewerController controller, PdfLink link) async {
    final dest = link.dest;
    if (dest != null) await controller.goToDest(dest); // inside the document only
    // A web or other external link is deliberately ignored: nothing opens outside STrading.
  }

  @override
  State<PdfViewerPage> createState() => _PdfViewerPageState();
}

class _PdfViewerPageState extends State<PdfViewerPage> {
  final PdfViewerController _controller = PdfViewerController();
  // A unique name per open, so no other screen ever reuses this document.
  final String _source = 'protected-${math.Random.secure().nextInt(1 << 32)}';
  int? _page;
  int? _pages;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return ViewerScaffold(
      title: widget.title,
      footer: _pages == null
          ? null
          : Padding(
              padding: const EdgeInsets.all(Space.s3),
              child: Text('${_page ?? 1} / $_pages', style: AppType.labelM.copyWith(color: colors.viewerTextSecondary)),
            ),
      child: PdfViewer.data(
        widget.bytes,
        sourceName: _source,
        controller: _controller,
        params: PdfViewerParams(
          textSelectionParams: const PdfTextSelectionParams(),
          linkHandlerParams: PdfLinkHandlerParams(
            onLinkTap: (link) => unawaited(PdfViewerPage.handleLink(_controller, link)),
          ),
          errorBannerBuilder: (context, error, stackTrace, documentRef) => const _ViewerMessage(ViewerText.unreadable),
          onViewerReady: (document, controller) => setState(() {
            _pages = document.pages.length;
            _page = controller.pageNumber;
          }),
          onPageChanged: (page) => setState(() => _page = page),
        ),
      ),
    );
  }
}

/// Video or audio from the protected store, with minimal controls (play, scrub, 10-second
/// skips). It pauses whenever the app leaves the foreground.
class MediaPlayerPage extends ConsumerStatefulWidget {
  const MediaPlayerPage({
    required this.title,
    required this.account,
    required this.licence,
    required this.index,
    required this.video,
    super.key,
  });

  final String title;
  final String account;
  final String licence;
  final int index;
  final bool video;

  @override
  ConsumerState<MediaPlayerPage> createState() => _MediaPlayerPageState();
}

class _MediaPlayerPageState extends ConsumerState<MediaPlayerPage> with WidgetsBindingObserver {
  ProtectedPlayer? _player;
  bool _failed = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    unawaited(_create());
  }

  Future<void> _create() async {
    try {
      final player = await ref
          .read(protectedPlayerFactoryProvider)
          .create(account: widget.account, licence: widget.licence, index: widget.index, video: widget.video);
      if (!mounted) {
        await player.dispose();
        return;
      }
      setState(() => _player = player);
    } on Object {
      if (mounted) setState(() => _failed = true);
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) unawaited(_player?.pause());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    unawaited(_player?.dispose());
    super.dispose();
  }

  String _clock(Duration d) {
    String two(int n) => n.toString().padLeft(2, '0');
    final h = d.inHours;
    final m = d.inMinutes.remainder(60);
    final s = d.inSeconds.remainder(60);
    return h > 0 ? '$h:${two(m)}:${two(s)}' : '${two(m)}:${two(s)}';
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final player = _player;
    if (_failed) return ViewerScaffold(title: widget.title, child: const _ViewerMessage(ViewerText.playbackFailed));
    if (player == null) {
      return ViewerScaffold(
        title: widget.title,
        child: const Center(child: CircularProgressIndicator()),
      );
    }
    return ValueListenableBuilder<PlayerState>(
      valueListenable: player.state,
      builder: (context, state, _) {
        if (state.failed) {
          return ViewerScaffold(title: widget.title, child: const _ViewerMessage(ViewerText.playbackFailed));
        }
        final total = state.duration.inMilliseconds;
        final position = state.position.inMilliseconds.clamp(0, total == 0 ? 0 : total);
        final texture = player.textureId;
        return ViewerScaffold(
          title: widget.title,
          footer: Padding(
            padding: const EdgeInsets.fromLTRB(Space.s4, 0, Space.s4, Space.s3),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Semantics(
                  label: 'Position',
                  value: '${_clock(state.position)} of ${_clock(state.duration)}',
                  child: Slider(
                    value: position.toDouble(),
                    max: math.max(total, 1).toDouble(),
                    onChanged: total == 0 ? null : (v) => unawaited(player.seekTo(Duration(milliseconds: v.round()))),
                  ),
                ),
                Row(
                  children: [
                    Text(_clock(state.position), style: AppType.labelM.copyWith(color: colors.viewerTextSecondary)),
                    const Spacer(),
                    _ControlButton(
                      icon: Symbols.replay_10_rounded,
                      label: 'Back 10 seconds',
                      onPressed: () => unawaited(player.seekTo(state.position - const Duration(seconds: 10))),
                    ),
                    _ControlButton(
                      icon: state.playing ? Symbols.pause_rounded : Symbols.play_arrow_rounded,
                      label: state.playing ? 'Pause' : 'Play',
                      onPressed: () => unawaited(state.playing ? player.pause() : player.play()),
                    ),
                    _ControlButton(
                      icon: Symbols.forward_10_rounded,
                      label: 'Forward 10 seconds',
                      onPressed: () => unawaited(player.seekTo(state.position + const Duration(seconds: 10))),
                    ),
                    const Spacer(),
                    Text(_clock(state.duration), style: AppType.labelM.copyWith(color: colors.viewerTextSecondary)),
                  ],
                ),
              ],
            ),
          ),
          child: Center(
            child: texture != null
                ? AspectRatio(
                    aspectRatio: state.aspectRatio,
                    child: Texture(textureId: texture),
                  )
                : Icon(Symbols.music_note_rounded, size: 96, color: colors.viewerTextSecondary),
          ),
        );
      },
    );
  }
}

class _ControlButton extends StatelessWidget {
  const _ControlButton({required this.icon, required this.label, required this.onPressed});

  final IconData icon;
  final String label;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) => Semantics(
    container: true,
    button: true,
    label: label,
    excludeSemantics: true,
    onTap: onPressed,
    child: SizedBox.square(
      dimension: Sizes.touch + 8,
      child: IconButton(
        onPressed: onPressed,
        icon: Icon(icon, size: 32, color: AppColors.of(context).viewerText),
      ),
    ),
  );
}
