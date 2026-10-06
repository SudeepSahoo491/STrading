/// Small building blocks shared by the authentication screens.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../design/design.dart';

/// Rebuilds every second while [active], for visible countdowns (rate limits and the
/// resend timer). Countdown digits are never animated (design system §12).
class SecondTicker extends StatefulWidget {
  const SecondTicker({required this.active, required this.builder, super.key});

  final bool active;
  final WidgetBuilder builder;

  @override
  State<SecondTicker> createState() => _SecondTickerState();
}

class _SecondTickerState extends State<SecondTicker> {
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _sync();
  }

  @override
  void didUpdateWidget(SecondTicker oldWidget) {
    super.didUpdateWidget(oldWidget);
    _sync();
  }

  void _sync() {
    if (widget.active && _timer == null) {
      _timer = Timer.periodic(const Duration(seconds: 1), (_) {
        if (mounted) setState(() {});
      });
    } else if (!widget.active) {
      _timer?.cancel();
      _timer = null;
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.builder(context);
}

/// An inline error under an action (state spec §2, RATE LIMITED): announced as a live
/// region, True Pink Deep text with an icon.
class InlineError extends StatelessWidget {
  const InlineError(this.message, {super.key});

  final String message;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Semantics(
      liveRegion: true,
      container: true,
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.only(top: 1),
            child: Icon(Symbols.error_rounded, size: Sizes.iconXs, color: colors.errorText),
          ),
          const SizedBox(width: Space.s1),
          Expanded(
            child: Text(message, style: AppType.bodyS.copyWith(color: colors.errorText)),
          ),
        ],
      ),
    );
  }
}

/// The page frame of the sign-in screens: page margins, a centred column of at most
/// 480 dp on wide screens, scrolling under large text, and the sticky action bar,
/// which stays above the keyboard.
class AuthScaffold extends StatelessWidget {
  const AuthScaffold({required this.content, required this.actions, this.top, super.key});

  final Widget? top;
  final List<Widget> content;
  final List<Widget> actions;

  @override
  Widget build(BuildContext context) {
    final margin = Space.pageMargin(MediaQuery.sizeOf(context).width);
    return ClayScope(
      child: Scaffold(
        body: SafeArea(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (top != null) top!,
              Expanded(
                child: SingleChildScrollView(
                  padding: EdgeInsets.fromLTRB(margin, Space.s4, margin, Space.s6),
                  child: Center(
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(maxWidth: 480),
                      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: content),
                    ),
                  ),
                ),
              ),
              Center(
                heightFactor: 1,
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 512),
                  child: StStickyActionBar(children: actions),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
