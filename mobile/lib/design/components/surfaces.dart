/// Cards, rows, stat cards, banners, status pills and skeletons (design system §10.2,
/// §10.3, §10.5). Rows, pills and banners are flat; cards are subtle clay.
library;

import 'package:flutter/material.dart';

import '../clay/clay_surface.dart';
import '../tokens/colors.dart';
import '../tokens/depth.dart';
import '../tokens/motion.dart';
import '../tokens/spacing.dart';
import '../tokens/typography.dart';
import 'data_display.dart' show stacksAtTextScale;
import 'glyphs.dart';

/// A subtle-clay card. Navigating cards are tappable and keep a 48 dp target.
class StCard extends StatelessWidget {
  const StCard({required this.child, this.onTap, this.semanticLabel, this.padding, super.key});

  final Widget child;
  final VoidCallback? onTap;
  final String? semanticLabel;
  final EdgeInsetsGeometry? padding;

  @override
  Widget build(BuildContext context) {
    final card = ClaySurface(
      level: ClayLevel.subtle,
      borderRadius: Radii.card,
      padding: padding ?? const EdgeInsets.all(Space.s4),
      child: child,
    );
    if (onTap == null) return card;
    return Semantics(
      button: true,
      label: semanticLabel,
      child: Material(
        type: MaterialType.transparency,
        child: InkWell(onTap: onTap, borderRadius: Radii.card, splashFactory: NoSplash.splashFactory, child: card),
      ),
    );
  }
}

/// A flat list row: leading tile, title, up to two secondary lines and a trailing
/// element. One focus node with a combined label; minimum height 56 dp.
class StListRow extends StatelessWidget {
  const StListRow({
    required this.title,
    this.subtitle,
    this.detail,
    this.leading,
    this.trailing,
    this.onTap,
    this.semanticLabel,
    super.key,
  });

  final String title;
  final String? subtitle;
  final Widget? detail;
  final Widget? leading;
  final Widget? trailing;
  final VoidCallback? onTap;
  final String? semanticLabel;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final row = ConstrainedBox(
      constraints: const BoxConstraints(minHeight: 56),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
        child: Row(
          children: [
            if (leading != null) ...[leading!, const SizedBox(width: Space.s3)],
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(title, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                  if (subtitle != null) Text(subtitle!, style: AppType.caption.copyWith(color: colors.textTertiary)),
                  if (detail != null) detail!,
                ],
              ),
            ),
            if (trailing != null) ...[const SizedBox(width: Space.s3), trailing!],
          ],
        ),
      ),
    );
    return MergeSemantics(
      child: Semantics(
        button: onTap != null,
        label: semanticLabel,
        child: onTap == null
            ? row
            : Material(
                type: MaterialType.transparency,
                child: InkWell(onTap: onTap, splashFactory: NoSplash.splashFactory, child: row),
              ),
      ),
    );
  }
}

/// A 40 dp icon tile for rows: neutral, a status family, or platform credit.
class StIconTile extends StatelessWidget {
  const StIconTile({this.icon, this.family, this.credit = false, super.key});

  final IconData? icon;
  final StatusFamily? family;
  final bool credit;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final status = family == null ? null : colors.status(family!);
    final background = credit ? colors.creditContainer : (status?.container ?? colors.surfaceInset);
    final foreground = credit ? colors.credit : (status?.foreground ?? colors.textSecondary);
    return Container(
      width: Sizes.iconTile,
      height: Sizes.iconTile,
      decoration: BoxDecoration(color: background, borderRadius: BorderRadius.circular(14)),
      alignment: Alignment.center,
      child: credit
          ? CreditGlyph(color: foreground, size: Sizes.iconSm)
          : Icon(icon, size: Sizes.iconSm, color: foreground),
    );
  }
}

/// A status pill: flat, container colour, icon and text. Never colour alone.
class StStatusPill extends StatelessWidget {
  const StStatusPill({required this.family, required this.label, required this.icon, super.key})
    : assert(label != '', 'A status pill always carries a text label.');

  final StatusFamily family;
  final String label;
  final IconData icon;

  @override
  Widget build(BuildContext context) {
    final status = AppColors.of(context).status(family);
    return Semantics(
      label: label,
      excludeSemantics: true,
      child: Container(
        constraints: const BoxConstraints(minHeight: Sizes.pill),
        padding: const EdgeInsets.only(left: Space.s2, right: 10),
        decoration: BoxDecoration(color: status.container, borderRadius: Radii.pill),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: Sizes.iconXs, color: status.foreground),
            const SizedBox(width: Space.s1),
            Flexible(
              child: Text(label, style: AppType.labelM.copyWith(color: status.onContainer)),
            ),
          ],
        ),
      ),
    );
  }
}

/// A flat, persistent in-flow banner (offline, restricted, additional evidence…).
class StBanner extends StatelessWidget {
  const StBanner({required this.family, required this.message, required this.icon, this.action, super.key});

  final StatusFamily family;
  final String message;
  final IconData icon;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    final status = AppColors.of(context).status(family);
    // Under large text the action moves below the message, so the message keeps the
    // full width (found on the device at 200 %: it wrapped one word per line).
    final stack = action != null && stacksAtTextScale(context);
    final text = Text(message, style: AppType.bodyS.copyWith(color: status.onContainer));
    return Semantics(
      liveRegion: true,
      container: true,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: Space.s3, vertical: 10),
        decoration: BoxDecoration(color: status.container, borderRadius: Radii.input),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Padding(
              padding: const EdgeInsets.only(top: 1),
              child: Icon(icon, size: 18, color: status.foreground),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: stack
                  ? Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        text,
                        const SizedBox(height: Space.s1),
                        action!,
                      ],
                    )
                  : text,
            ),
            if (action != null && !stack) ...[const SizedBox(width: Space.s2), action!],
          ],
        ),
      ),
    );
  }
}

/// A dense stat card: label above value. Credit values carry the credit glyph.
class StStatCard extends StatelessWidget {
  const StStatCard({required this.label, required this.value, this.credit = false, super.key});

  final String label;

  /// A server display string (never computed by the app).
  final String value;
  final bool credit;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      container: true,
      label: credit ? '$label, $value, platform credit' : '$label, $value',
      excludeSemantics: true,
      child: ClaySurface(
        level: ClayLevel.subtle,
        borderRadius: const BorderRadius.all(Radius.circular(18)),
        padding: const EdgeInsets.all(Space.s3),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(label, style: AppType.labelM.copyWith(color: colors.textSecondary)),
            const SizedBox(height: Space.s1),
            Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                if (credit) ...[CreditGlyph(color: colors.credit, size: 16), const SizedBox(width: Space.s1)],
                Flexible(
                  child: Text(
                    value,
                    style: AppType.amountM.copyWith(color: credit ? colors.credit : colors.textPrimary),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

/// A skeleton block. It pulses gently unless reduced motion is on.
class StSkeleton extends StatefulWidget {
  const StSkeleton({this.width, this.height = 12, super.key});

  final double? width;
  final double height;

  @override
  State<StSkeleton> createState() => _StSkeletonState();
}

class _StSkeletonState extends State<StSkeleton> with SingleTickerProviderStateMixin {
  late final AnimationController _controller = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 1200),
  );

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (AppMotion.reduced(context)) {
      _controller.stop();
      _controller.value = 0;
    } else if (!_controller.isAnimating) {
      _controller.repeat(reverse: true);
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return ExcludeSemantics(
      child: FadeTransition(
        opacity: Tween<double>(begin: 1, end: 0.55).animate(_controller),
        child: Container(
          width: widget.width,
          height: widget.height,
          decoration: BoxDecoration(color: colors.surfaceInset, borderRadius: BorderRadius.circular(widget.height / 2)),
        ),
      ),
    );
  }
}
