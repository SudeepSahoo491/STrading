/// The in-app update prompt (owner change request #18, D-146).
///
/// The app is installed from the STrading website, not a store, so nothing updates it on its
/// own. The server's `GET /v1/config/public` names the latest build and the oldest build still
/// allowed (Android build numbers), with the website's download link:
///
/// * older than the minimum: "Update required" replaces every screen, sign-in included;
/// * older than the latest: a "new version" banner the member can put off until the next start;
/// * a failed read, or nothing published: no prompt. The prompt is guidance; the server checks
///   every request on its own merits.
///
/// "Download update" opens the website's APK link in the browser; Android asks the member to
/// confirm the install. The state is read at start and whenever the app returns to the
/// foreground.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/network/api_failure.dart';
import '../../core/network/json_fields.dart';
import '../../core/providers.dart';
import '../../design/design.dart';

abstract final class AppUpdateText {
  static const String requiredTitle = 'Update required';
  static const String requiredMessage =
      'This version of STrading is no longer supported. Download the latest version to continue.';
  static const String available = 'A new version of STrading is available.';
  static const String download = 'Download update';
  static const String update = 'Update';
  static const String later = 'Later';
  static const String tryAgain = 'Try again';
  static const String openFailed =
      'The download could not be opened. Open the STrading website in your browser to download the latest version.';
}

enum AppUpdateKind { none, available, required }

@immutable
class AppUpdateStatus {
  const AppUpdateStatus(this.kind, {this.downloadUrl});

  static const AppUpdateStatus none = AppUpdateStatus(AppUpdateKind.none);

  final AppUpdateKind kind;
  final String? downloadUrl;

  /// Compares the installed build with the server's numbers.
  static AppUpdateStatus decide({required int? installed, required Object? config}) {
    if (installed == null) return none;
    try {
      final raw = asJsonObject(config)['app_update'];
      if (raw == null) return none;
      final update = asJsonObject(raw);
      final latest = update.integer('latest_version_code');
      final minimum = update.integer('minimum_version_code');
      final url = update.str('download_url');
      if (!url.startsWith('https://')) return none;
      if (installed < minimum) return AppUpdateStatus(AppUpdateKind.required, downloadUrl: url);
      if (installed < latest) return AppUpdateStatus(AppUpdateKind.available, downloadUrl: url);
      return none;
    } on ApiFailure {
      return none; // a malformed answer never blocks the app
    }
  }
}

/// The installed build number and the browser download (MainActivity, `app_update` channel).
class AppUpdatePlatform {
  const AppUpdatePlatform([this._channel = const MethodChannel(channelName)]);

  static const String channelName = 'com.strading.app/app_update';

  final MethodChannel _channel;

  /// The installed build (Android `versionCode`), or `null` when it cannot be read.
  Future<int?> installedBuild() async {
    try {
      return await _channel.invokeMethod<int>('versionCode');
    } on PlatformException {
      return null;
    } on MissingPluginException {
      return null;
    }
  }

  /// Opens the download in the browser; `false` when nothing could open it.
  Future<bool> openDownload(String url) async {
    try {
      return await _channel.invokeMethod<bool>('openDownload', {'url': url}) ?? false;
    } on PlatformException {
      return false;
    } on MissingPluginException {
      return false;
    }
  }
}

final appUpdatePlatformProvider = Provider<AppUpdatePlatform>((ref) => const AppUpdatePlatform());

final appUpdateProvider = FutureProvider<AppUpdateStatus>((ref) async {
  final installed = await ref.read(appUpdatePlatformProvider).installedBuild();
  if (installed == null) return AppUpdateStatus.none;
  try {
    final response = await ref.read(apiClientProvider).get('/v1/config/public', authenticated: false);
    return AppUpdateStatus.decide(installed: installed, config: response.data);
  } on ApiFailure {
    return AppUpdateStatus.none;
  }
});

/// Wraps the whole app (sign-in included): the required notice, or the app with the
/// "new version" banner until the member chooses "Later".
class AppUpdateGate extends ConsumerStatefulWidget {
  const AppUpdateGate({required this.child, super.key});

  final Widget child;

  @override
  ConsumerState<AppUpdateGate> createState() => _AppUpdateGateState();
}

class _AppUpdateGateState extends ConsumerState<AppUpdateGate> with WidgetsBindingObserver {
  bool _later = false;
  bool _openFailed = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) ref.invalidate(appUpdateProvider);
  }

  Future<void> _download(String url) async {
    final opened = await ref.read(appUpdatePlatformProvider).openDownload(url);
    if (mounted) setState(() => _openFailed = !opened);
  }

  @override
  Widget build(BuildContext context) {
    final async = ref.watch(appUpdateProvider);
    final status = async.value ?? AppUpdateStatus.none;
    final url = status.downloadUrl;
    if (status.kind == AppUpdateKind.required && url != null) {
      return ClayScope(
        child: Scaffold(
          body: StFullScreenState(
            motif: SpotMotif.maintenance,
            title: AppUpdateText.requiredTitle,
            message: _openFailed ? AppUpdateText.openFailed : AppUpdateText.requiredMessage,
            action: StButton(label: AppUpdateText.download, expand: true, onPressed: () => _download(url)),
            secondary: StButton.text(label: AppUpdateText.tryAgain, onPressed: () => ref.invalidate(appUpdateProvider)),
          ),
        ),
      );
    }
    if (status.kind != AppUpdateKind.available || url == null || _later) return widget.child;
    return Stack(
      fit: StackFit.expand,
      children: [
        widget.child,
        Positioned(
          left: Space.s4,
          right: Space.s4,
          bottom: Space.s4 + MediaQuery.paddingOf(context).bottom + 72,
          child: Material(
            type: MaterialType.transparency,
            child: StBanner(
              family: StatusFamily.info,
              icon: Icons.system_update_rounded,
              message: _openFailed ? AppUpdateText.openFailed : AppUpdateText.available,
              action: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  StButton.text(label: AppUpdateText.later, onPressed: () => setState(() => _later = true)),
                  StButton.text(label: AppUpdateText.update, onPressed: () => _download(url)),
                ],
              ),
            ),
          ),
        ),
      ],
    );
  }
}
