/// Buttons (design system §10.1). Every state pairs depth with a non-shadow cue:
/// pressed darkens the fill, focus draws a ring, disabled drops all depth and
/// changes the fill, loading swaps the label for a spinner without changing width.
library;

import 'package:flutter/material.dart';

import '../clay/clay_surface.dart';
import '../tokens/colors.dart';
import '../tokens/depth.dart';
import '../tokens/motion.dart';
import '../tokens/spacing.dart';
import '../tokens/typography.dart';

enum StButtonVariant { primary, secondary, tonal, text, destructive }

class StButton extends StatefulWidget {
  const StButton({
    required this.label,
    required this.onPressed,
    this.variant = StButtonVariant.primary,
    this.icon,
    this.loading = false,
    this.expand = false,
    this.semanticLabel,
    this.flat = false,
    super.key,
  });

  const StButton.secondary({
    required this.label,
    required this.onPressed,
    this.icon,
    this.loading = false,
    this.expand = false,
    this.semanticLabel,
    this.flat = false,
    super.key,
  }) : variant = StButtonVariant.secondary;

  const StButton.tonal({
    required this.label,
    required this.onPressed,
    this.icon,
    this.loading = false,
    this.expand = false,
    this.semanticLabel,
    this.flat = false,
    super.key,
  }) : variant = StButtonVariant.tonal;

  const StButton.text({
    required this.label,
    required this.onPressed,
    this.icon,
    this.loading = false,
    this.expand = false,
    this.semanticLabel,
    this.flat = false,
    super.key,
  }) : variant = StButtonVariant.text;

  const StButton.destructive({
    required this.label,
    required this.onPressed,
    this.icon,
    this.loading = false,
    this.expand = false,
    this.semanticLabel,
    this.flat = false,
    super.key,
  }) : variant = StButtonVariant.destructive;

  /// Sentence case (C-16).
  final String label;

  /// Null disables the button.
  final VoidCallback? onPressed;
  final StButtonVariant variant;
  final IconData? icon;
  final bool loading;
  final bool expand;
  final String? semanticLabel;

  /// Drops the button's depth while keeping its fill: for actions inside a card,
  /// whose contents stay flat (design system §6.4; screen spec §0, BUY).
  final bool flat;

  @override
  State<StButton> createState() => _StButtonState();
}

class _StButtonState extends State<StButton> {
  bool _pressed = false;
  bool _focused = false;

  bool get _enabled => widget.onPressed != null && !widget.loading;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final variant = widget.variant;
    final disabled = widget.onPressed == null;

    late final Color fill;
    late final Color foreground;
    late ClayLevel level;
    var onPrimary = false;
    BoxBorder? border;

    if (disabled) {
      fill = variant == StButtonVariant.text ? Colors.transparent : colors.surfaceInset;
      foreground = colors.textDisabled;
      level = ClayLevel.flat;
    } else {
      switch (variant) {
        case StButtonVariant.primary:
          fill = _pressed ? colors.primaryPressed : colors.primary;
          foreground = colors.onPrimary;
          level = ClayLevel.elevated;
          onPrimary = true;
        case StButtonVariant.secondary:
          fill = _pressed ? colors.background : colors.surface;
          foreground = colors.textPrimary;
          level = ClayLevel.subtle;
          border = Border.all(color: colors.borderStrong);
        case StButtonVariant.tonal:
          fill = _pressed ? colors.surfaceInset : colors.primaryContainer;
          foreground = colors.primary;
          level = ClayLevel.subtle;
        case StButtonVariant.text:
          fill = _pressed ? colors.surfaceInset : Colors.transparent;
          foreground = colors.primary;
          level = ClayLevel.flat;
        case StButtonVariant.destructive:
          fill = _pressed ? const Color(0xFF9A0B2B) : colors.errorText;
          foreground = const Color(0xFFFFFFFF);
          level = ClayLevel.subtle;
          onPrimary = true;
      }
    }

    if (widget.flat) level = ClayLevel.flat;

    final height = widget.expand ? Sizes.buttonLarge : Sizes.button;
    final label = Text(widget.label, style: AppType.labelL.copyWith(color: foreground), maxLines: 1);
    final content = Row(
      mainAxisSize: widget.expand ? MainAxisSize.max : MainAxisSize.min,
      mainAxisAlignment: MainAxisAlignment.center,
      children: [
        if (widget.icon != null) ...[
          Icon(widget.icon, size: Sizes.iconSm, color: foreground),
          const SizedBox(width: Space.s2),
        ],
        Flexible(child: label),
      ],
    );

    final body = Stack(
      alignment: Alignment.center,
      children: [
        Opacity(opacity: widget.loading ? 0 : 1, child: content),
        if (widget.loading)
          SizedBox.square(
            dimension: Sizes.iconSm,
            child: CircularProgressIndicator(strokeWidth: 2, color: foreground),
          ),
      ],
    );

    final surface = ClaySurface(
      level: level,
      color: fill,
      onPrimary: onPrimary,
      pressed: _pressed && level != ClayLevel.flat,
      border: border,
      borderRadius: Radii.button,
      child: ConstrainedBox(
        constraints: BoxConstraints(minHeight: height, minWidth: Sizes.touch),
        child: Padding(
          padding: EdgeInsets.symmetric(horizontal: variant == StButtonVariant.text ? Space.s3 : Space.s5),
          // heightFactor 1: the button keeps its own height inside any parent.
          child: Center(widthFactor: widget.expand ? null : 1, heightFactor: 1, child: body),
        ),
      ),
    );

    // excludeSemantics hides the inner InkWell, so the tap action is declared here:
    // TalkBack's double-tap needs it.
    return Semantics(
      container: true,
      button: true,
      enabled: _enabled,
      label: widget.semanticLabel ?? widget.label,
      onTap: _enabled ? widget.onPressed : null,
      excludeSemantics: true,
      child: SizedBox(
        width: widget.expand ? double.infinity : null,
        // Centred: in a stretched column (sticky bars, sheets) the visible button sits
        // in the middle of its row instead of the top-left corner, so a tap on the
        // button lands on it.
        child: Stack(
          alignment: Alignment.center,
          clipBehavior: Clip.none,
          children: [
            Material(
              type: MaterialType.transparency,
              child: InkWell(
                onTap: _enabled ? widget.onPressed : null,
                borderRadius: Radii.button,
                splashFactory: NoSplash.splashFactory,
                overlayColor: const WidgetStatePropertyAll(Colors.transparent),
                onHighlightChanged: (value) => setState(() => _pressed = value && _enabled),
                onFocusChange: (value) => setState(() => _focused = value),
                child: surface,
              ),
            ),
            if (_focused)
              const Positioned(left: -4, top: -4, right: -4, bottom: -4, child: _FocusRing(radius: Radii.md)),
          ],
        ),
      ),
    );
  }
}

/// The 2 dp Cyprus focus ring drawn outside a 2 dp gap.
class _FocusRing extends StatelessWidget {
  const _FocusRing({required this.radius});

  final double radius;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return IgnorePointer(
      child: DecoratedBox(
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(radius + 4),
          border: Border.all(color: colors.focusRing, width: 2),
        ),
      ),
    );
  }
}

/// A 40 dp round floating control with a 48 dp target: back, close, Message Box.
class StFloatingIconButton extends StatelessWidget {
  const StFloatingIconButton({
    required this.icon,
    required this.semanticLabel,
    required this.onPressed,
    this.badgeCount,
    super.key,
  });

  final IconData icon;
  final String semanticLabel;
  final VoidCallback? onPressed;
  final int? badgeCount;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final count = badgeCount ?? 0;
    final label = count > 0 ? '$semanticLabel, $count unread' : semanticLabel;
    return Semantics(
      container: true,
      button: true,
      label: label,
      onTap: onPressed,
      excludeSemantics: true,
      child: SizedBox.square(
        dimension: Sizes.touch,
        child: Material(
          type: MaterialType.transparency,
          child: InkWell(
            customBorder: const CircleBorder(),
            splashFactory: NoSplash.splashFactory,
            onTap: onPressed,
            child: Center(
              child: Stack(
                clipBehavior: Clip.none,
                children: [
                  ClaySurface(
                    level: ClayLevel.subtle,
                    borderRadius: BorderRadius.circular(Radii.full),
                    child: SizedBox.square(
                      dimension: Sizes.floatingIcon,
                      child: Icon(icon, size: 21, color: colors.textPrimary),
                    ),
                  ),
                  if (count > 0) Positioned(top: -4, right: -4, child: StBadge(count: count)),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The unread badge: Dark Gray with Tiffany numerals (12.13:1), capped at 99+.
class StBadge extends StatelessWidget {
  const StBadge({required this.count, super.key});

  final int count;

  static String labelFor(int count) => count > 99 ? '99+' : '$count';

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return ExcludeSemantics(
      child: Container(
        constraints: const BoxConstraints(minWidth: 18, minHeight: 18),
        padding: const EdgeInsets.symmetric(horizontal: 5),
        decoration: BoxDecoration(color: colors.badgeBackground, borderRadius: Radii.pill),
        alignment: Alignment.center,
        child: Text(labelFor(count), style: AppType.labelS.copyWith(color: colors.badgeText, height: 1)),
      ),
    );
  }
}

/// The extended floating action used for Customer Care in MY (C-9). It collapses to a
/// circle while the page scrolls down ([extended] false) and keeps its label for
/// assistive technology either way; the change is instant under reduced motion. [alert]
/// adds a red dot (with a light ring for contrast on Cyprus) for an unread reply, also
/// announced in words ([alertLabel]) so it never depends on colour alone (D-102).
class StExtendedFab extends StatelessWidget {
  const StExtendedFab({
    required this.icon,
    required this.label,
    required this.onPressed,
    this.extended = true,
    this.alert = false,
    this.alertLabel,
    super.key,
  });

  final IconData icon;
  final String label;
  final VoidCallback onPressed;
  final bool extended;
  final bool alert;
  final String? alertLabel;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final radius = BorderRadius.circular(extended ? 18 : Sizes.buttonLarge / 2);
    final button = Semantics(
      container: true,
      button: true,
      label: label,
      value: alert ? alertLabel : null,
      onTap: onPressed,
      excludeSemantics: true,
      child: Material(
        type: MaterialType.transparency,
        child: InkWell(
          onTap: onPressed,
          borderRadius: radius,
          splashFactory: NoSplash.splashFactory,
          child: ClaySurface(
            level: ClayLevel.elevated,
            onPrimary: true,
            color: colors.primary,
            borderRadius: radius,
            child: AnimatedSize(
              duration: AppMotion.reduced(context) ? Duration.zero : AppMotion.standard,
              curve: AppMotion.standardCurve,
              child: ConstrainedBox(
                // Grows with large text instead of clipping the label.
                constraints: const BoxConstraints(minHeight: Sizes.buttonLarge, minWidth: Sizes.buttonLarge),
                child: Padding(
                  padding: extended ? const EdgeInsets.only(left: 14, right: 18) : EdgeInsets.zero,
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      // Tiffany on Cyprus: 7.19:1.
                      Icon(icon, size: 22, color: colors.accent),
                      if (extended) ...[
                        const SizedBox(width: Space.s2),
                        Flexible(
                          child: Text(label, style: AppType.labelL.copyWith(color: colors.onPrimary)),
                        ),
                      ],
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
    if (!alert) return button;
    return Stack(
      clipBehavior: Clip.none,
      children: [
        button,
        Positioned(
          top: -2,
          right: -2,
          child: ExcludeSemantics(
            child: Container(
              key: const ValueKey('fab-alert-dot'),
              width: 14,
              height: 14,
              decoration: BoxDecoration(
                color: colors.errorText,
                shape: BoxShape.circle,
                border: Border.all(color: colors.onPrimary, width: 2),
              ),
            ),
          ),
        ),
      ],
    );
  }
}
