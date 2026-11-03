/// Maintenance mode (UI_SPEC §1; screen spec §1.8; state spec MAINTENANCE; D-119 item 5).
///
/// * The state is the server's (`GET /v1/config/public`), read when the tabs open, when the
///   app returns to the foreground and on "Try again". A failed read never shows the notice:
///   the server refuses what it must refuse with `MAINTENANCE_MODE` anyway.
/// * While it is on, the tabs show the full-screen notice with the server's text. "Open my
///   orders" lets someone finish an order that is already running (paying, sending evidence,
///   asking for help), which the server keeps open during maintenance. Only those pages open:
///   every other tab shows the notice again (owner, D-121).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routes.dart';
import '../../core/network/api_failure.dart';
import '../../core/network/json_fields.dart';
import '../../core/providers.dart';
import '../../design/design.dart';

abstract final class MaintenanceText {
  static const String title = 'Under maintenance';
  static const String fallback = 'STrading is under maintenance. Please try again later.';
  static const String tryAgain = 'Try again';
  static const String openOrders = 'Open my orders';
}

class MaintenanceState {
  const MaintenanceState({required this.active, this.message});

  factory MaintenanceState.fromJson(Object? value) {
    final maintenance = asJsonObject(value).obj('maintenance');
    return MaintenanceState(active: maintenance.flag('active'), message: maintenance.optStr('message'));
  }

  static const MaintenanceState off = MaintenanceState(active: false);

  final bool active;
  final String? message;
}

final maintenanceProvider = FutureProvider<MaintenanceState>((ref) async {
  try {
    final response = await ref.read(apiClientProvider).get('/v1/config/public', authenticated: false);
    return MaintenanceState.fromJson(response.data);
  } on ApiFailure {
    return MaintenanceState.off;
  }
});

/// The tab pages that stay open during maintenance: a person's own orders and Customer Care.
const List<String> maintenanceOpenPaths = [Routes.myPurchases, Routes.mySales, Routes.mySupport];

bool openDuringMaintenance(String location) =>
    maintenanceOpenPaths.any((path) => location == path || location.startsWith('$path/'));

/// Wraps the tabs: the notice while maintenance is on (except on the order pages), the tabs
/// otherwise.
class MaintenanceGate extends ConsumerStatefulWidget {
  const MaintenanceGate({required this.location, required this.child, super.key});

  /// The current location in the tabs.
  final String location;
  final Widget child;

  @override
  ConsumerState<MaintenanceGate> createState() => _MaintenanceGateState();
}

class _MaintenanceGateState extends ConsumerState<MaintenanceGate> with WidgetsBindingObserver {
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
    if (state == AppLifecycleState.resumed) ref.invalidate(maintenanceProvider);
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(maintenanceProvider);
    final maintenance = state.value;
    if (maintenance == null || !maintenance.active || openDuringMaintenance(widget.location)) {
      return widget.child;
    }
    return ClayScope(
      child: Scaffold(
        body: MaintenanceNotice(
          message: maintenance.message,
          checking: state.isLoading,
          onRetry: () => ref.invalidate(maintenanceProvider),
          onOpenOrders: () => context.go(Routes.myPurchases),
        ),
      ),
    );
  }
}

class MaintenanceNotice extends StatelessWidget {
  const MaintenanceNotice({
    required this.onRetry,
    required this.onOpenOrders,
    this.message,
    this.checking = false,
    super.key,
  });

  final String? message;
  final bool checking;
  final VoidCallback onRetry;
  final VoidCallback onOpenOrders;

  @override
  Widget build(BuildContext context) => StFullScreenState(
    motif: SpotMotif.maintenance,
    title: MaintenanceText.title,
    message: (message ?? '').trim().isEmpty ? MaintenanceText.fallback : message!,
    action: StButton(label: MaintenanceText.tryAgain, expand: true, loading: checking, onPressed: onRetry),
    secondary: StButton.text(label: MaintenanceText.openOrders, onPressed: onOpenOrders),
  );
}
