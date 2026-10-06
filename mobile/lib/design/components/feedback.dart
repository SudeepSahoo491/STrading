/// Full-screen states, spot illustrations, the sticky action bar and snackbars
/// (design system §9, §10.5, §17; state spec §2).
///
/// Spot illustrations are "soft tile" drawings: a Sand Light tile with one subtle
/// highlight and 1.5 dp line details; restricted and error motifs use a thin True
/// Pink Deep stroke on Sand Deep, never a pink fill. No people, money or 3D.
library;

import 'package:flutter/material.dart';

import '../tokens/colors.dart';
import '../tokens/spacing.dart';
import '../tokens/typography.dart';

enum SpotMotif { offline, restricted, error, protected }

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
    canvas.drawRRect(tile, Paint()..color = _semantic ? Palette.sandDeep : Palette.sandLight);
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
    }
  }

  @override
  bool shouldRepaint(_SoftTilePainter oldDelegate) => oldDelegate.motif != motif;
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
