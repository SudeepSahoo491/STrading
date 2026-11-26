/// The tutorial (owner decision D-155, change request #21).
///
/// * [TutorialFab]: a floating "Tutorial" button at the bottom right of Home, with a red dot
///   while there is unread content. Its menu: "Mark as read", "Hide for now" (back when the app
///   reopens) and "Remove permanently" (asks "Do you want to remove the tutorial permanently?").
///   New content from the Super Admin brings a removed button back once, with the red dot.
/// * [showTutorialOverlay]: like the welcome bonus, over the whole screen. The page behind stays
///   faintly visible, blurred and dimmed, around the card; a tap there closes the tutorial. Up to
///   three slots, each a heading with its text and its video; the member swipes between them.
///   Videos play from short-lived links on the native player; nothing is downloaded or saved.
library;

import 'dart:async';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../core/media/protected_player.dart';
import '../../../core/providers.dart';
import '../../../design/design.dart';
import '../application/tutorial_state.dart';
import '../data/support_models.dart';

abstract final class TutorialText {
  static const String button = 'Tutorial';
  static const String menu = 'Tutorial options';
  static const String markRead = 'Mark as read';
  static const String hide = 'Hide for now';
  static const String remove = 'Remove permanently';
  static const String removeTitle = 'Remove the tutorial?';
  static const String removeQuestion = 'Do you want to remove the tutorial permanently?';
  static const String removeConfirm = 'Remove';
  static const String close = 'Close the tutorial';
  static const String failed = "This video can't be played right now. Please try again later.";
  static const String swipe = 'Swipe to see the next one';
  static const String unread = 'new';
}

/// The floating Tutorial button for Home; nothing when there is no tutorial to show.
class TutorialFab extends ConsumerWidget {
  const TutorialFab({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final button = ref.watch(tutorialButtonProvider);
    final resources = button.resources;
    if (!button.visible || resources == null) return const SizedBox.shrink();
    final version = resources.contentVersion!;
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        _MenuButton(version: version),
        const SizedBox(width: Space.s2),
        StExtendedFab(
          icon: Symbols.play_circle_rounded,
          label: TutorialText.button,
          alert: button.unread,
          alertLabel: TutorialText.unread,
          onPressed: () {
            unawaited(ref.read(tutorialPrefsProvider.notifier).markRead(version));
            unawaited(showTutorialOverlay(context, resources.tutorials));
          },
        ),
      ],
    );
  }
}

enum _MenuChoice { read, hide, remove }

class _MenuButton extends ConsumerWidget {
  const _MenuButton({required this.version});

  final String version;

  Future<void> _choose(BuildContext context, WidgetRef ref, _MenuChoice choice) async {
    switch (choice) {
      case _MenuChoice.read:
        await ref.read(tutorialPrefsProvider.notifier).markRead(version);
      case _MenuChoice.hide:
        ref.read(tutorialHiddenForNowProvider.notifier).hide();
      case _MenuChoice.remove:
        final yes = await showStConfirmDialog(
          context,
          title: TutorialText.removeTitle,
          message: TutorialText.removeQuestion,
          confirmLabel: TutorialText.removeConfirm,
        );
        if (yes) await ref.read(tutorialPrefsProvider.notifier).removePermanently(version);
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = AppColors.of(context);
    return Material(
      color: colors.surface,
      shape: const CircleBorder(),
      elevation: 3,
      child: PopupMenuButton<_MenuChoice>(
        tooltip: TutorialText.menu,
        icon: Icon(Symbols.more_vert_rounded, color: colors.textSecondary),
        onSelected: (choice) => unawaited(_choose(context, ref, choice)),
        itemBuilder: (_) => const [
          PopupMenuItem(value: _MenuChoice.read, child: Text(TutorialText.markRead)),
          PopupMenuItem(value: _MenuChoice.hide, child: Text(TutorialText.hide)),
          PopupMenuItem(value: _MenuChoice.remove, child: Text(TutorialText.remove)),
        ],
      ),
    );
  }
}

/// Shows the tutorial over the whole screen; a tap outside the card, Back or the close button
/// closes it.
Future<void> showTutorialOverlay(BuildContext context, List<TutorialItem> items) => showGeneralDialog<void>(
  context: context,
  barrierDismissible: false,
  barrierColor: Colors.transparent,
  transitionDuration: const Duration(milliseconds: 260),
  pageBuilder: (context, _, _) => TutorialOverlay(items: items),
  transitionBuilder: (context, animation, _, child) => FadeTransition(opacity: animation, child: child),
);

class TutorialOverlay extends ConsumerStatefulWidget {
  const TutorialOverlay({required this.items, super.key});

  final List<TutorialItem> items;

  @override
  ConsumerState<TutorialOverlay> createState() => _TutorialOverlayState();
}

class _TutorialOverlayState extends ConsumerState<TutorialOverlay> with WidgetsBindingObserver {
  final PageController _pages = PageController();
  int _current = 0;
  ProtectedPlayer? _player;
  bool _failed = false;
  int _generation = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    unawaited(_open(0));
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _generation++;
    unawaited(_player?.dispose());
    _pages.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) unawaited(_player?.pause());
  }

  /// Only the slot on screen has a player; moving on releases the previous one.
  Future<void> _open(int index) async {
    final generation = ++_generation;
    final previous = _player;
    setState(() {
      _player = null;
      _failed = false;
    });
    await previous?.dispose();
    final url = widget.items[index].videoUrl;
    if (url == null) return;
    try {
      final player = await ref.read(streamPlayerFactoryProvider).stream(url);
      if (!mounted || generation != _generation) {
        await player.dispose();
        return;
      }
      setState(() => _player = player);
      await player.play();
    } on Exception {
      if (mounted && generation == _generation) setState(() => _failed = true);
    }
  }

  void _onPage(int index) {
    if (index == _current) return;
    setState(() => _current = index);
    unawaited(_open(index));
  }

  void _close() => Navigator.of(context).pop();

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final size = MediaQuery.sizeOf(context);
    return Material(
      type: MaterialType.transparency,
      child: Stack(
        fit: StackFit.expand,
        children: [
          // The page behind, faint and blurred; a tap on it closes the tutorial.
          Semantics(
            button: true,
            label: TutorialText.close,
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: _close,
              child: BackdropFilter(
                filter: ui.ImageFilter.blur(sigmaX: 9, sigmaY: 9),
                child: const ColoredBox(color: Color(0x990B0B0B)),
              ),
            ),
          ),
          SafeArea(
            child: Center(
              child: ConstrainedBox(
                constraints: BoxConstraints(maxWidth: 520, maxHeight: size.height * 0.86),
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: Space.s5),
                  child: _card(context, colors),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _card(BuildContext context, AppColors colors) => DecoratedBox(
    decoration: BoxDecoration(
      color: colors.viewerBackground,
      borderRadius: BorderRadius.circular(Radii.xl),
      boxShadow: const [BoxShadow(color: Color(0x66000000), blurRadius: 24, offset: Offset(0, 14))],
    ),
    child: ClipRRect(
      borderRadius: BorderRadius.circular(Radii.xl),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Align(
            alignment: Alignment.centerRight,
            child: IconButton(
              tooltip: TutorialText.close,
              onPressed: _close,
              icon: Icon(Symbols.close_rounded, color: colors.viewerText),
            ),
          ),
          Flexible(
            child: PageView.builder(
              controller: _pages,
              itemCount: widget.items.length,
              onPageChanged: _onPage,
              itemBuilder: (context, index) => _Slot(
                item: widget.items[index],
                player: index == _current ? _player : null,
                failed: index == _current && _failed,
              ),
            ),
          ),
          if (widget.items.length > 1) ...[
            const SizedBox(height: Space.s2),
            _Dots(count: widget.items.length, current: _current),
            Padding(
              padding: const EdgeInsets.only(top: Space.s1),
              child: Text(
                TutorialText.swipe,
                textAlign: TextAlign.center,
                style: AppType.caption.copyWith(color: colors.viewerTextSecondary),
              ),
            ),
          ],
          const SizedBox(height: Space.s4),
        ],
      ),
    ),
  );
}

class _Slot extends StatelessWidget {
  const _Slot({required this.item, required this.player, required this.failed});

  final TutorialItem item;
  final ProtectedPlayer? player;
  final bool failed;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final body = item.body;
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(Space.s4, 0, Space.s4, Space.s2),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(item.heading, style: AppType.titleM.copyWith(color: colors.viewerText)),
          if (item.videoUrl != null) ...[
            const SizedBox(height: Space.s3),
            ClipRRect(
              borderRadius: BorderRadius.circular(Radii.lg),
              child: ColoredBox(
                color: colors.viewerSurface,
                child: _VideoArea(player: player, failed: failed),
              ),
            ),
          ],
          if (body != null) ...[
            const SizedBox(height: Space.s3),
            Text(body, style: AppType.bodyM.copyWith(color: colors.viewerText)),
          ],
        ],
      ),
    );
  }
}

class _VideoArea extends StatelessWidget {
  const _VideoArea({required this.player, required this.failed});

  final ProtectedPlayer? player;
  final bool failed;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final current = player;
    Widget placeholder(Widget child) => AspectRatio(
      aspectRatio: 16 / 9,
      child: Center(child: child),
    );
    if (failed) {
      return placeholder(
        Padding(
          padding: const EdgeInsets.all(Space.s4),
          child: Text(
            TutorialText.failed,
            textAlign: TextAlign.center,
            style: AppType.bodyM.copyWith(color: colors.viewerTextSecondary),
          ),
        ),
      );
    }
    final texture = current?.textureId;
    if (current == null || texture == null) {
      return placeholder(Icon(Symbols.play_circle_rounded, size: 56, color: colors.viewerTextSecondary));
    }
    return ValueListenableBuilder<PlayerState>(
      valueListenable: current.state,
      builder: (context, state, _) {
        if (state.failed) {
          return placeholder(
            Text(TutorialText.failed, style: AppType.bodyM.copyWith(color: colors.viewerTextSecondary)),
          );
        }
        final total = state.duration.inMilliseconds;
        final progress = total > 0 ? (state.position.inMilliseconds / total).clamp(0.0, 1.0) : 0.0;
        return GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: () => unawaited(
            state.ended
                ? current.seekTo(Duration.zero).then((_) => current.play())
                : (state.playing ? current.pause() : current.play()),
          ),
          child: Semantics(
            button: true,
            label: state.playing ? 'Pause video' : 'Play video',
            child: AspectRatio(
              aspectRatio: state.aspectRatio,
              child: Stack(
                fit: StackFit.expand,
                children: [
                  Texture(textureId: texture),
                  if (state.buffering && !state.ready) const Center(child: CircularProgressIndicator()),
                  if (!state.playing && state.ready)
                    Center(
                      child: Icon(
                        state.ended ? Symbols.replay_rounded : Symbols.play_circle_rounded,
                        size: 64,
                        color: colors.viewerText,
                      ),
                    ),
                  Align(
                    alignment: Alignment.bottomCenter,
                    child: LinearProgressIndicator(
                      value: progress,
                      minHeight: 3,
                      backgroundColor: colors.viewerBackground.withValues(alpha: 0.4),
                      color: colors.viewerAccent,
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}

class _Dots extends StatelessWidget {
  const _Dots({required this.count, required this.current});

  final int count;
  final int current;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      label: 'Part ${current + 1} of $count',
      child: Row(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          for (var i = 0; i < count; i++)
            AnimatedContainer(
              duration: const Duration(milliseconds: 200),
              margin: const EdgeInsets.symmetric(horizontal: 4),
              width: i == current ? 18 : 8,
              height: 8,
              decoration: BoxDecoration(
                color: i == current ? colors.viewerText : colors.viewerTextSecondary.withValues(alpha: 0.5),
                borderRadius: BorderRadius.circular(Radii.full),
              ),
            ),
        ],
      ),
    );
  }
}
