/// Custom STrading glyphs drawn on the 24 dp grid (design system §8). The final
/// artwork comes from the brand stage (C-5); these are the functional placeholders
/// the value-concept rules depend on.
library;

import 'package:flutter/widgets.dart';

/// The platform-credit glyph: a four-point spark (C-21).
class CreditGlyph extends StatelessWidget {
  const CreditGlyph({required this.color, this.size = 18, super.key});

  final Color color;
  final double size;

  @override
  Widget build(BuildContext context) => ExcludeSemantics(
    child: CustomPaint(size: Size.square(size), painter: _CreditPainter(color)),
  );
}

class _CreditPainter extends CustomPainter {
  _CreditPainter(this.color);

  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final s = size.width / 24;
    final paint = Paint()..color = color;
    Path spark(double cx, double cy, double r) {
      final q = r * 0.18;
      return Path()
        ..moveTo(cx, cy - r)
        ..quadraticBezierTo(cx + q, cy - q, cx + r, cy)
        ..quadraticBezierTo(cx + q, cy + q, cx, cy + r)
        ..quadraticBezierTo(cx - q, cy + q, cx - r, cy)
        ..quadraticBezierTo(cx - q, cy - q, cx, cy - r)
        ..close();
    }

    canvas.drawPath(spark(12 * s, 10 * s, 6.5 * s), paint);
    canvas.drawPath(spark(18 * s, 17.8 * s, 2.8 * s), paint);
  }

  @override
  bool shouldRepaint(_CreditPainter oldDelegate) => oldDelegate.color != color;
}

/// The capacity glyph: an upward arrow under a ceiling bar.
class CeilingGlyph extends StatelessWidget {
  const CeilingGlyph({required this.color, this.size = 18, super.key});

  final Color color;
  final double size;

  @override
  Widget build(BuildContext context) => ExcludeSemantics(
    child: CustomPaint(size: Size.square(size), painter: _CeilingPainter(color)),
  );
}

class _CeilingPainter extends CustomPainter {
  _CeilingPainter(this.color);

  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final s = size.width / 24;
    final paint = Paint()
      ..color = color
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2 * s
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round;
    canvas.drawLine(Offset(4 * s, 4.5 * s), Offset(20 * s, 4.5 * s), paint);
    canvas.drawLine(Offset(12 * s, 20 * s), Offset(12 * s, 9 * s), paint);
    canvas.drawPath(
      Path()
        ..moveTo(7.5 * s, 13.5 * s)
        ..lineTo(12 * s, 9 * s)
        ..lineTo(16.5 * s, 13.5 * s),
      paint,
    );
  }

  @override
  bool shouldRepaint(_CeilingPainter oldDelegate) => oldDelegate.color != color;
}
