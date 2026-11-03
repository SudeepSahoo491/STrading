/// The single widget that draws clay depth, and the debug-time rules that keep it
/// restrained (design system §6.4):
///
/// * no raised clay inside raised clay, except a selected control inside a subtle card;
/// * no inset well inside another inset well;
/// * at most three elevated surfaces inside one [ClayScope] (one screen).
///
/// The rules are asserted in debug and test builds, so a violation fails a widget
/// test instead of shipping.
library;

import 'package:flutter/material.dart';

import '../tokens/colors.dart';
import '../tokens/depth.dart';
import '../tokens/motion.dart';

/// Marks one screen for the elevated-surface budget.
class ClayScope extends StatefulWidget {
  const ClayScope({required this.child, super.key});

  static const int maxElevated = 3;

  final Widget child;

  @override
  State<ClayScope> createState() => ClayScopeState();

  static ClayScopeState? maybeOf(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<_ClayScopeMarker>()?.state;
}

class ClayScopeState extends State<ClayScope> {
  int _elevated = 0;

  int get elevatedCount => _elevated;

  void register() {
    _elevated++;
    assert(() {
      if (_elevated > ClayScope.maxElevated) {
        _reportDesignViolation(
          'Cyprus Clay allows at most ${ClayScope.maxElevated} elevated surfaces per screen '
          '(design system §6.4); found $_elevated.',
        );
      }
      return true;
    }());
  }

  void unregister() => _elevated--;

  @override
  Widget build(BuildContext context) => _ClayScopeMarker(state: this, child: widget.child);
}

class _ClayScopeMarker extends InheritedWidget {
  const _ClayScopeMarker({required this.state, required super.child});

  final ClayScopeState state;

  @override
  bool updateShouldNotify(_ClayScopeMarker oldWidget) => false;
}

class _ClayAncestor extends InheritedWidget {
  const _ClayAncestor({required this.level, required super.child});

  final ClayLevel level;

  @override
  bool updateShouldNotify(_ClayAncestor oldWidget) => oldWidget.level != level;
}

/// Reports a design-rule violation in debug and test builds without breaking the
/// widget tree (a widget test sees it through `tester.takeException()`).
void _reportDesignViolation(String message) {
  FlutterError.reportError(FlutterErrorDetails(exception: FlutterError(message), library: 'STrading design system'));
}

bool _raised(ClayLevel level) => level == ClayLevel.subtle || level == ClayLevel.elevated;

/// Draws one surface at a depth level. Tactile levels add the inner highlight; the
/// elevated level counts against the screen's budget.
class ClaySurface extends StatefulWidget {
  const ClaySurface({
    required this.level,
    required this.child,
    this.color,
    this.borderRadius = const BorderRadius.all(Radius.circular(22)),
    this.border,
    this.padding,
    this.onPrimary = false,
    this.pressed = false,
    this.selectedControl = false,
    super.key,
  });

  final ClayLevel level;
  final Widget child;
  final Color? color;
  final BorderRadius borderRadius;
  final BoxBorder? border;
  final EdgeInsetsGeometry? padding;

  /// True for Cyprus fills: the highlight and shadow use the Cyprus recipe.
  final bool onPrimary;

  /// Pressed: the surface sinks and its outer shadow collapses (with a fill change
  /// supplied by the caller, so depth is never the only cue).
  final bool pressed;

  /// A selected control (chip, segment, radio card) may rise inside a subtle card.
  final bool selectedControl;

  @override
  State<ClaySurface> createState() => _ClaySurfaceState();
}

class _ClaySurfaceState extends State<ClaySurface> {
  ClayScopeState? _scope;
  bool _registered = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _checkNesting();
    _syncRegistration();
  }

  @override
  void didUpdateWidget(ClaySurface oldWidget) {
    super.didUpdateWidget(oldWidget);
    _syncRegistration();
  }

  void _checkNesting() {
    final ancestor = context.dependOnInheritedWidgetOfExactType<_ClayAncestor>()?.level;
    assert(() {
      if (ancestor == null) return true;
      final level = widget.level;
      if (level == ClayLevel.inset && ancestor == ClayLevel.inset) {
        _reportDesignViolation('No inset well inside another inset well (design system §6.4).');
      }
      if (_raised(level) && _raised(ancestor)) {
        final allowed = widget.selectedControl && ancestor == ClayLevel.subtle;
        if (!allowed) {
          _reportDesignViolation(
            'No clay inside clay (design system §6.4): a ${level.name} surface inside a '
            '${ancestor.name} surface. Only a selected control may rise inside a subtle card.',
          );
        }
      }
      return true;
    }());
  }

  void _syncRegistration() {
    final wantsRegistration = widget.level == ClayLevel.elevated;
    final scope = ClayScope.maybeOf(context);
    if (_registered && (!wantsRegistration || !identical(scope, _scope))) {
      _scope?.unregister();
      _registered = false;
    }
    _scope = scope;
    if (wantsRegistration && !_registered && scope != null) {
      scope.register();
      _registered = true;
    }
  }

  // A surface leaves the budget when it leaves the tree, not when it is disposed at the
  // end of the frame: switching a selected chip or segment never counts both at once.
  @override
  void deactivate() {
    if (_registered) _scope?.unregister();
    _registered = false;
    super.deactivate();
  }

  @override
  void activate() {
    super.activate();
    _syncRegistration();
  }

  @override
  void dispose() {
    if (_registered) _scope?.unregister();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final level = widget.level;
    final fill =
        widget.color ??
        switch (level) {
          ClayLevel.inset => colors.surfaceInset,
          ClayLevel.flat => colors.background,
          _ => colors.surface,
        };
    final shadows = widget.pressed ? ClayShadows.pressed : ClayShadows.forLevel(level, onPrimary: widget.onPrimary);
    final Gradient? overlay = switch (level) {
      ClayLevel.subtle || ClayLevel.elevated when !widget.pressed => clayHighlight(
        onPrimary: widget.onPrimary,
        strong: level == ClayLevel.elevated,
      ),
      ClayLevel.inset => insetShade,
      _ => null,
    };
    // Press sinks in 90 ms and releases in 160 ms; reduced motion makes it instant
    // (the fill change still marks the state).
    final duration = AppMotion.of(context, widget.pressed ? AppMotion.pressIn : AppMotion.pressOut);
    return _ClayAncestor(
      level: level,
      child: AnimatedContainer(
        duration: duration,
        curve: AppMotion.standardCurve,
        transform: Matrix4.translationValues(0, widget.pressed ? 1 : 0, 0),
        decoration: BoxDecoration(
          color: fill,
          borderRadius: widget.borderRadius,
          border: widget.border,
          boxShadow: shadows,
        ),
        foregroundDecoration: overlay == null
            ? null
            : BoxDecoration(borderRadius: widget.borderRadius, gradient: overlay),
        padding: widget.padding,
        child: widget.child,
      ),
    );
  }
}
