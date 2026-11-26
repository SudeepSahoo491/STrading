/// The app shell: HOME · BUY · SELL · TEAM · MY (UI_SPEC §3). A bottom bar on phones,
/// a navigation rail from 600 dp. Re-tapping the active tab returns it to its root.
library;

import 'package:flutter/material.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../design/design.dart';
import '../features/owned/application/owned_auto_delivery.dart';
import '../features/promotions/presentation/welcome_bonus_overlay.dart';

const List<StNavDestination> kTabDestinations = [
  StNavDestination(label: 'Home', icon: Symbols.home_rounded),
  StNavDestination(label: 'Buy', icon: Symbols.storefront_rounded),
  StNavDestination(label: 'Sell', icon: Symbols.sell_rounded),
  StNavDestination(label: 'Team', icon: Symbols.group_rounded),
  StNavDestination(label: 'My', icon: Symbols.account_circle_rounded),
];

class AppShell extends StatelessWidget {
  const AppShell({required this.navigationShell, super.key});

  final StatefulNavigationShell navigationShell;

  void _select(int index) => navigationShell.goBranch(index, initialLocation: index == navigationShell.currentIndex);

  @override
  Widget build(BuildContext context) {
    final width = MediaQuery.sizeOf(context).width;
    final wide = widthClassOf(width) != WidthClass.compact;
    // Each tab root owns its ClayScope (the elevated budget is per screen).
    final Widget body = navigationShell;
    // The welcome bonus claim screen covers the whole shell while one is claimable (D-124).
    // D-156: purchased items come onto the phone by themselves while the app is open.
    if (wide) {
      return OwnedAutoDelivery(
        child: WelcomeBonusGate(
          child: Scaffold(
            body: Row(
              children: [
                StNavRail(
                  destinations: kTabDestinations,
                  selectedIndex: navigationShell.currentIndex,
                  onSelected: _select,
                ),
                Expanded(child: body),
              ],
            ),
          ),
        ),
      );
    }
    return OwnedAutoDelivery(
      child: WelcomeBonusGate(
        child: Scaffold(
          body: body,
          bottomNavigationBar: StNavBar(
            destinations: kTabDestinations,
            selectedIndex: navigationShell.currentIndex,
            onSelected: _select,
          ),
        ),
      ),
    );
  }
}
