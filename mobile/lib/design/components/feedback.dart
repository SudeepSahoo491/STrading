/// Full-screen states, spot illustrations, the sticky action bar and snackbars
/// (design system §9, §10.5, §17; state spec §2).
///
/// Spot illustrations are "soft tile" drawings: a Sand Light tile with one subtle
/// highlight and 1.5 dp line details; restricted and error motifs use a thin True
/// Pink Deep stroke on Sand Deep, never a pink fill. No people, money or 3D.
library;

import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../tokens/colors.dart';
import '../tokens/spacing.dart';
import '../tokens/typography.dart';
import 'buttons.dart';

/// The spot motifs (design system §9): states, and the empty states "no products"
/// (three tiles on a shelf, the third dashed), "no purchases" (a licence seal) and
/// "no sales / listings" (a tag), "no referrals" (two linked tiles) and "no records" (ruled
/// lines).
enum SpotMotif { offline, restricted, error, protected, shelf, seal, tag, team, ledger, maintenance }

class StSpotIllustration extends StatelessWidget {
  const StSpotIllustration({required this.motif, super.key});

  final SpotMotif motif;

  @override
  Widget build(BuildContext context) {
    final small = MediaQuery.sizeOf(context).width < 360;
    final size = small ? 96.0 : Sizes.illustration;
    return ExcludeSemantics(
      child: SizedBox.square(
        dimension: size,
        child: CustomPaint(painter: _SoftTilePainter(motif)),
      ),
    );
  }
}

class _SoftTilePainter extends CustomPainter {
  _SoftTilePainter(this.motif);

  final SpotMotif motif;

  bool get _semantic => motif == SpotMotif.restricted || motif == SpotMotif.error;

  @override
  void paint(Canvas canvas, Size size) {
    final s = size.width / 120;
    final tile = RRect.fromRectAndRadius(Rect.fromLTWH(16 * s, 16 * s, 88 * s, 88 * s), Radius.circular(26 * s));
    canvas.drawRRect(
      tile.shift(Offset(0, 4 * s)),
      Paint()
        ..color = const Color(0x143C321E)
        ..maskFilter = MaskFilter.blur(BlurStyle.normal, 6 * s),
    );
    // Maintenance keeps its own turmeric tint (design system §9: "the illustration tile tint only").
    final fill = motif == SpotMotif.maintenance
        ? Palette.warningContainer
        : (_semantic ? Palette.sandDeep : Palette.sandLight);
    canvas.drawRRect(tile, Paint()..color = fill);
    // One L1-style top highlight.
    canvas.drawRRect(
      tile.deflate(1 * s),
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1 * s
        ..shader = const LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [Color(0xBFFFFFFF), Color(0x00FFFFFF)],
          stops: [0, 0.3],
        ).createShader(tile.outerRect),
    );
    final line = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.5 * s
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round
      ..color = Palette.darkGray.withValues(alpha: 0.6);
    final accent = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.5 * s
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round
      ..color = Palette.truePinkDeep;
    final c = Offset(60 * s, 60 * s);
    switch (motif) {
      case SpotMotif.offline:
        for (final r in [10.0, 18.0, 26.0]) {
          final rect = Rect.fromCircle(center: c.translate(0, 12 * s), radius: r * s);
          canvas.drawArc(rect, 3.6, 0.9, false, line);
          canvas.drawArc(rect, 5.0, 0.8, false, line);
        }
        canvas.drawCircle(c.translate(0, 12 * s), 2 * s, line..style = PaintingStyle.fill);
      case SpotMotif.restricted:
        final body = RRect.fromRectAndRadius(
          Rect.fromCenter(center: c.translate(0, 8 * s), width: 34 * s, height: 26 * s),
          Radius.circular(6 * s),
        );
        canvas.drawRRect(body, accent);
        canvas.drawArc(
          Rect.fromCenter(center: c.translate(0, -6 * s), width: 22 * s, height: 24 * s),
          3.14159,
          3.14159,
          false,
          accent,
        );
        canvas.drawLine(c.translate(0, 5 * s), c.translate(0, 12 * s), accent);
      case SpotMotif.error:
        canvas.drawLine(c.translate(0, -14 * s), c.translate(0, 6 * s), accent);
        canvas.drawCircle(c.translate(0, 15 * s), 1.6 * s, accent..style = PaintingStyle.fill);
      case SpotMotif.protected:
        final shield = Path()
          ..moveTo(c.dx, c.dy - 22 * s)
          ..lineTo(c.dx + 18 * s, c.dy - 14 * s)
          ..quadraticBezierTo(c.dx + 18 * s, c.dy + 12 * s, c.dx, c.dy + 22 * s)
          ..quadraticBezierTo(c.dx - 18 * s, c.dy + 12 * s, c.dx - 18 * s, c.dy - 14 * s)
          ..close();
        canvas.drawPath(shield, line);
        canvas.drawPath(
          Path()
            ..moveTo(c.dx - 7 * s, c.dy)
            ..lineTo(c.dx - 2 * s, c.dy + 6 * s)
            ..lineTo(c.dx + 8 * s, c.dy - 6 * s),
          line,
        );
      case SpotMotif.shelf:
        canvas.drawLine(c.translate(-28 * s, 16 * s), c.translate(28 * s, 16 * s), line);
        for (final dx in [-22.0, -4.0]) {
          canvas.drawRRect(
            RRect.fromRectAndRadius(Rect.fromLTWH(c.dx + dx * s, c.dy - 6 * s, 14 * s, 18 * s), Radius.circular(3 * s)),
            line,
          );
        }
        // The third tile is outlined and dashed: the empty place on the shelf.
        final empty = Path()
          ..addRRect(
            RRect.fromRectAndRadius(Rect.fromLTWH(c.dx + 14 * s, c.dy - 6 * s, 14 * s, 18 * s), Radius.circular(3 * s)),
          );
        for (final metric in empty.computeMetrics()) {
          for (var d = 0.0; d < metric.length; d += 5 * s) {
            canvas.drawPath(metric.extractPath(d, d + 2.5 * s), line);
          }
        }
      case SpotMotif.seal:
        canvas.drawCircle(c.translate(0, -4 * s), 14 * s, line);
        canvas.drawPath(
          Path()
            ..moveTo(c.dx - 8 * s, c.dy + 7 * s)
            ..lineTo(c.dx - 11 * s, c.dy + 22 * s)
            ..lineTo(c.dx - 4 * s, c.dy + 18 * s)
            ..lineTo(c.dx, c.dy + 23 * s)
            ..moveTo(c.dx + 8 * s, c.dy + 7 * s)
            ..lineTo(c.dx + 11 * s, c.dy + 22 * s)
            ..lineTo(c.dx + 4 * s, c.dy + 18 * s),
          line,
        );
      case SpotMotif.tag:
        final tag = Path()
          ..moveTo(c.dx - 20 * s, c.dy - 10 * s)
          ..lineTo(c.dx + 4 * s, c.dy - 10 * s)
          ..lineTo(c.dx + 20 * s, c.dy + 2 * s)
          ..lineTo(c.dx + 4 * s, c.dy + 14 * s)
          ..lineTo(c.dx - 20 * s, c.dy + 14 * s)
          ..close();
        canvas.drawPath(tag, line);
        canvas.drawCircle(c.translate(-12 * s, 2 * s), 2.5 * s, line);
      case SpotMotif.team:
        for (final dx in [-24.0, 6.0]) {
          canvas.drawRRect(
            RRect.fromRectAndRadius(Rect.fromLTWH(c.dx + dx * s, c.dy - 9 * s, 18 * s, 18 * s), Radius.circular(5 * s)),
            line,
          );
        }
        canvas.drawLine(c.translate(-6 * s, 0), c.translate(6 * s, 0), line);
      case SpotMotif.ledger:
        for (final dy in [-12.0, -2.0, 8.0, 18.0]) {
          canvas.drawLine(c.translate(-22 * s, dy * s), c.translate(dy == 18 ? 6 * s : 22 * s, dy * s), line);
        }
      case SpotMotif.maintenance:
        // A wrench crossing a gear outline (design system §9).
        final gear = c.translate(6 * s, -6 * s);
        canvas.drawCircle(gear, 11 * s, line);
        canvas.drawCircle(gear, 4 * s, line);
        for (var i = 0; i < 8; i++) {
          final angle = i * 3.14159 / 4;
          final direction = Offset(math.cos(angle), math.sin(angle));
          canvas.drawLine(gear + direction * (11 * s), gear + direction * (15 * s), line);
        }
        canvas.drawLine(c.translate(-20 * s, 20 * s), c.translate(-6 * s, 6 * s), line);
        canvas.drawCircle(c.translate(-3 * s, 3 * s), 4 * s, line);
    }
  }

  @override
  bool shouldRepaint(_SoftTilePainter oldDelegate) => oldDelegate.motif != motif;
}

/// An in-body state (EMPTY, ERROR, OFFLINE; state spec §1, §2): the illustration, a
/// heading, one line and at most one action. Used inside a screen's scroll view.
class StStateBlock extends StatelessWidget {
  const StStateBlock({required this.motif, required this.title, required this.message, this.action, super.key});

  final SpotMotif motif;
  final String title;
  final String message;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: Space.s8),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 420),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              StSpotIllustration(motif: motif),
              const SizedBox(height: Space.s4),
              Semantics(
                container: true,
                header: true,
                child: Text(
                  title,
                  textAlign: TextAlign.center,
                  style: AppType.titleL.copyWith(color: colors.textPrimary),
                ),
              ),
              const SizedBox(height: Space.s2),
              // Its own node, so TalkBack reads the heading first, then this line
              // (found on the device: the line sat on the parent node and was read first).
              Semantics(
                container: true,
                child: Text(
                  message,
                  textAlign: TextAlign.center,
                  style: AppType.bodyM.copyWith(color: colors.textSecondary),
                ),
              ),
              if (action != null) ...[const SizedBox(height: Space.s5), action!],
            ],
          ),
        ),
      ),
    );
  }
}

/// ERROR (state spec §1): a calm heading, the safe server message if any, and Retry.
/// The request ID is never shown.
class StErrorState extends StatelessWidget {
  const StErrorState({required this.onRetry, this.message, this.retrying = false, super.key});

  final VoidCallback onRetry;
  final String? message;
  final bool retrying;

  @override
  Widget build(BuildContext context) => StStateBlock(
    motif: SpotMotif.error,
    title: 'Something went wrong',
    message: message ?? "We couldn't load this. Try again.",
    action: StButton.secondary(label: 'Retry', loading: retrying, onPressed: onRetry),
  );
}

/// OFFLINE (state spec §2): the body of HOME and BUY while the device is offline.
class StOfflineState extends StatelessWidget {
  const StOfflineState({required this.onRetry, this.retrying = false, super.key});

  final VoidCallback onRetry;
  final bool retrying;

  @override
  Widget build(BuildContext context) => StStateBlock(
    motif: SpotMotif.offline,
    title: "You're offline",
    message: 'Connect to the internet to see this.',
    action: StButton(label: 'Try again', loading: retrying, onPressed: onRetry),
  );
}

/// A whole-screen state (restricted, offline, integrity failure, session states):
/// illustration, title, one or two lines, and at most one primary action.
class StFullScreenState extends StatelessWidget {
  const StFullScreenState({
    required this.motif,
    required this.title,
    required this.message,
    this.action,
    this.secondary,
    this.extra,
    super.key,
  });

  final SpotMotif motif;
  final String title;
  final String message;

  /// The single primary action (L2).
  final Widget? action;
  final Widget? secondary;

  /// Content between the message and the actions (for example a status pill).
  final Widget? extra;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final margin = Space.pageMargin(MediaQuery.sizeOf(context).width);
    return SafeArea(
      child: LayoutBuilder(
        builder: (context, constraints) => SingleChildScrollView(
          padding: EdgeInsets.symmetric(horizontal: margin, vertical: Space.s6),
          child: ConstrainedBox(
            constraints: BoxConstraints(minHeight: constraints.maxHeight - Space.s12),
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 480),
                child: Column(
                  mainAxisAlignment: MainAxisAlignment.center,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Center(child: StSpotIllustration(motif: motif)),
                    const SizedBox(height: Space.s6),
                    Semantics(
                      header: true,
                      liveRegion: true,
                      child: Text(
                        title,
                        textAlign: TextAlign.center,
                        style: AppType.headlineM.copyWith(color: colors.textPrimary),
                      ),
                    ),
                    const SizedBox(height: Space.s3),
                    Text(
                      message,
                      textAlign: TextAlign.center,
                      style: AppType.bodyL.copyWith(color: colors.textSecondary),
                    ),
                    if (extra != null) ...[const SizedBox(height: Space.s4), extra!],
                    if (action != null) ...[const SizedBox(height: Space.s8), action!],
                    if (secondary != null) ...[const SizedBox(height: Space.s3), secondary!],
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The bottom action area of a flow screen: the primary action stays reachable above
/// the keyboard and the system inset.
class StStickyActionBar extends StatelessWidget {
  const StStickyActionBar({required this.children, super.key});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    final margin = Space.pageMargin(MediaQuery.sizeOf(context).width);
    return SafeArea(
      top: false,
      child: Padding(
        padding: EdgeInsets.fromLTRB(margin, Space.s3, margin, Space.s4),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            for (var i = 0; i < children.length; i++) ...[if (i > 0) const SizedBox(height: Space.s2), children[i]],
          ],
        ),
      ),
    );
  }
}

/// A neutral snackbar (Dark Gray fill, Sand text; theme), announced politely.
void showStSnackbar(BuildContext context, String message) {
  final messenger = ScaffoldMessenger.maybeOf(context);
  if (messenger == null) return;
  messenger
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(message)));
}
