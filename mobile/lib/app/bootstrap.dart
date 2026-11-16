/// Startup: configuration, error boundary, licences and dependency overrides.
///
/// * The configuration is validated first; an invalid build shows a configuration
///   error and makes no request (fail closed).
/// * Uncaught errors are logged (redacted, debug builds only) and never shown to the
///   user with technical details; a broken widget renders a calm generic message.
library;

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/config/app_config.dart';
import '../core/logging/app_logger.dart';
import '../core/network/pinning.dart';
import '../core/providers.dart';
import '../design/components/brand.dart';
import '../design/tokens/colors.dart';
import '../design/tokens/typography.dart';
import '../features/auth/application/auth_providers.dart';
import '../features/auth/data/firebase_phone_verifier.dart';
import '../features/auth/data/phone_verifier.dart';
import 'app.dart';

/// Decodes the logo before the first frame, so the native launch screen hands over to the same
/// picture and never to an empty background. Bounded: a slow decode only loses that polish.
Future<void> _precacheBrandLogo() async {
  final decoded = Completer<void>();
  void finish() {
    if (!decoded.isCompleted) decoded.complete();
  }

  final stream = const AssetImage(StBrandLogo.asset).resolve(ImageConfiguration.empty);
  final listener = ImageStreamListener((_, _) => finish(), onError: (_, _) => finish());
  stream.addListener(listener);
  await decoded.future.timeout(const Duration(milliseconds: 400), onTimeout: finish);
  stream.removeListener(listener);
}

Future<void> bootstrap() async {
  final logger = AppLogger();
  await runZonedGuarded(() async {
    WidgetsFlutterBinding.ensureInitialized();
    _installErrorBoundary(logger);
    _registerLicences();

    final AppConfig config;
    try {
      config = AppConfig.fromBuild();
    } on ConfigurationError catch (error) {
      logger.error('Invalid build configuration: ${error.message}');
      runApp(const ConfigurationErrorApp());
      return;
    }

    final httpClient = await createHttpClient(config.pinning, rootBundle);
    final PhoneVerifier phoneVerifier;
    try {
      final project = config.firebaseProject;
      phoneVerifier = project != null
          ? await FirebaseProjectSetup.connect(project)
          : await FirebaseEmulatorSetup.connect(config);
    } on Object catch (error) {
      logger.error('Phone verification unavailable', error);
      runApp(const ConfigurationErrorApp());
      return;
    }
    await _precacheBrandLogo();
    runApp(
      ProviderScope(
        overrides: [
          appConfigProvider.overrideWithValue(config),
          httpClientProvider.overrideWithValue(httpClient),
          loggerProvider.overrideWithValue(logger),
          phoneVerifierProvider.overrideWithValue(phoneVerifier),
          sessionGuardProvider.overrideWith((ref) => ref.watch(sessionManagerProvider)),
          installationIdReaderProvider.overrideWith((ref) => ref.watch(installationIdProvider).read),
        ],
        child: const StradingRoot(),
      ),
    );
  }, (error, stack) => logger.error('Uncaught error', error));
}

void _installErrorBoundary(AppLogger logger) {
  FlutterError.onError = (details) {
    logger.error('Framework error: ${details.exceptionAsString()}', details.exception);
    if (kDebugMode) FlutterError.presentError(details);
  };
  PlatformDispatcher.instance.onError = (error, stack) {
    logger.error('Platform error', error);
    return true;
  };
  ErrorWidget.builder = (details) => const SafeErrorWidget();
}

void _registerLicences() {
  LicenseRegistry.addLicense(() async* {
    final text = await rootBundle.loadString('assets/licenses/Inter-OFL.txt');
    yield LicenseEntryWithLineBreaks(const ['Inter'], text);
  });
}

/// Replaces Flutter's red error box: no stack traces or exception text for users.
class SafeErrorWidget extends StatelessWidget {
  const SafeErrorWidget({super.key});

  @override
  Widget build(BuildContext context) {
    return Directionality(
      textDirection: TextDirection.ltr,
      child: ColoredBox(
        color: Palette.sand,
        child: Center(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Text(
              'Something went wrong on this screen.',
              textAlign: TextAlign.center,
              style: AppType.bodyM.copyWith(color: Palette.textSecondary),
            ),
          ),
        ),
      ),
    );
  }
}
