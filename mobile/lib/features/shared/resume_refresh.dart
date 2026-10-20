/// Refreshing a server value when the app returns to the foreground or the connection
/// returns (state spec §2), without timers or polling.
library;

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/network/connectivity.dart';

/// Calls [refresh] on resume and on reconnect while the provider that called it lives.
/// A binding observer, not `AppLifecycleListener`, so out-of-order lifecycle reports
/// never assert.
void refreshOnResumeAndReconnect(Ref ref, Future<void> Function() refresh) {
  final observer = _ResumeObserver(refresh);
  WidgetsBinding.instance.addObserver(observer);
  ref.onDispose(() => WidgetsBinding.instance.removeObserver(observer));
  ref.listen<ConnectivityStatus>(connectivityProvider, (previous, next) {
    if (previous == ConnectivityStatus.offline && next == ConnectivityStatus.online) refresh();
  });
}

class _ResumeObserver with WidgetsBindingObserver {
  _ResumeObserver(this.onResume);

  final Future<void> Function() onResume;

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) onResume();
  }
}
