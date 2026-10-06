/// The root widget. Light theme only for V1 (C-3); the system text size is honoured
/// (no clamping), and reduced motion is read from the platform.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../design/design.dart';
import '../features/auth/application/auth_route_guard.dart';
import 'router.dart';

class StradingApp extends StatelessWidget {
  const StradingApp({required this.router, super.key});

  final GoRouter router;

  @override
  Widget build(BuildContext context) {
    return MaterialApp.router(
      title: 'STrading',
      debugShowCheckedModeBanner: false,
      theme: StradingTheme.light(),
      themeMode: ThemeMode.light,
      routerConfig: router,
    );
  }
}

/// The app with session-driven routing: the router is created once and follows the
/// session state through [SessionRouteGuard].
class StradingRoot extends ConsumerStatefulWidget {
  const StradingRoot({super.key});

  @override
  ConsumerState<StradingRoot> createState() => _StradingRootState();
}

class _StradingRootState extends ConsumerState<StradingRoot> {
  late final SessionRouteGuard _guard = SessionRouteGuard(ref);
  late final GoRouter _router = createRouter(guard: _guard);

  @override
  void dispose() {
    _router.dispose();
    _guard.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => StradingApp(router: _router);
}

/// Shown when the build configuration is invalid (unknown environment, non-HTTPS
/// API, staging/production without pins). The app makes no request in this state.
class ConfigurationErrorApp extends StatelessWidget {
  const ConfigurationErrorApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'STrading',
      debugShowCheckedModeBanner: false,
      theme: StradingTheme.light(),
      home: const SafeErrorScreen(
        title: 'This build is not configured',
        message: 'This version of STrading cannot connect. Install an official build.',
      ),
    );
  }
}

/// A calm full-screen error with no technical details.
class SafeErrorScreen extends StatelessWidget {
  const SafeErrorScreen({required this.title, required this.message, super.key});

  final String title;
  final String message;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Scaffold(
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(Space.s6),
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Semantics(
                header: true,
                child: Text(title, style: AppType.headlineM.copyWith(color: colors.textPrimary)),
              ),
              const SizedBox(height: Space.s3),
              Text(message, style: AppType.bodyL.copyWith(color: colors.textSecondary)),
            ],
          ),
        ),
      ),
    );
  }
}
