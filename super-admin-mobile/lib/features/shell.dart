/// The workspace shell: one navigation and one content area. A nested navigator keeps the
/// navigation in place and lets a record return to its list with filters intact.
///
/// Wide (1100 dp and up): sidebar, collapsible to icons. Tablet: icon rail. Phone: drawer.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../design/theme.dart';
import 'catalog.dart';
import 'control_pages.dart';
import 'dashboard_page.dart';
import 'generic_pages.dart';
import 'tutorials_page.dart';
import 'user_pages.dart';

const Map<String, IconData> _icons = {
  'dashboard': Icons.space_dashboard_outlined,
  'health': Icons.monitor_heart_outlined,
  'verification': Icons.fact_check_outlined,
  'orders': Icons.receipt_long_outlined,
  'freezes': Icons.ac_unit_outlined,
  'refunds': Icons.currency_exchange_outlined,
  'users': Icons.group_outlined,
  'behaviour': Icons.psychology_outlined,
  'penalties': Icons.gavel_outlined,
  'referrals': Icons.account_tree_outlined,
  'moderation': Icons.verified_user_outlined,
  'reports': Icons.flag_outlined,
  'reviews': Icons.star_outline,
  'fraud': Icons.shield_outlined,
  'support': Icons.support_agent_outlined,
  'messages': Icons.mail_outline,
  'capacity': Icons.tune_outlined,
  'rewards': Icons.card_giftcard_outlined,
  'staff': Icons.badge_outlined,
  'audit': Icons.history_edu_outlined,
  'config': Icons.settings_outlined,
  'tutorials': Icons.ondemand_video_outlined,
  'account': Icons.lock_outline,
};

/// Opens another workspace from anywhere inside the shell, with filters where it has them.
class ShellScope extends InheritedWidget {
  const ShellScope({required this.open, required super.child, super.key});

  final void Function(String id, {Map<String, String> filters}) open;

  static ShellScope? maybeOf(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<ShellScope>();

  @override
  bool updateShouldNotify(ShellScope oldWidget) => false;
}

/// The root page of a workspace. Most are generic; the ones with their own workflow are not.
Widget workspaceFor(String id, AppServices services, Map<String, String> filters) => switch (id) {
  'dashboard' => DashboardPage(services: services),
  'audit' => AuditPage(services: services),
  'config' => ConfigPage(services: services),
  'capacity' => AdjustmentPage(services: services),
  'freezes' => FreezesPage(services: services, filters: filters),
  'behaviour' => BehaviourPage(services: services),
  'referrals' => ReferralsPage(services: services),
  'rewards' => RewardsPage(services: services),
  'messages' => MessagesPage(services: services),
  'tutorials' => TutorialsPage(services: services),
  _ => ScreenPage(spec: screenById(id), services: services, filters: filters),
};

class AdminShell extends StatefulWidget {
  const AdminShell({required this.services, super.key});

  final AppServices services;

  @override
  State<AdminShell> createState() => _AdminShellState();
}

class _AdminShellState extends State<AdminShell> {
  final _scaffold = GlobalKey<ScaffoldState>();
  final Map<String, GlobalKey<NavigatorState>> _navigators = {};
  final List<String> _opened = ['dashboard'];
  final Map<String, Map<String, String>> _filters = {};
  String _current = 'dashboard';
  bool _collapsed = false;

  GlobalKey<NavigatorState> _navigator(String id) =>
      _navigators.putIfAbsent(id, GlobalKey<NavigatorState>.new);

  /// A link with filters starts that workspace afresh; the menu returns to it as it was left.
  void _open(String id, {Map<String, String> filters = const {}}) {
    setState(() {
      _current = id;
      if (!_opened.contains(id)) _opened.add(id);
      if (filters.isNotEmpty) {
        _filters[id] = filters;
        _navigators.remove(id);
      }
    });
    _scaffold.currentState?.closeDrawer();
  }

  Future<void> _logout() async {
    await widget.services.session.logout();
    widget.services.session.onEnded?.call();
  }

  /// Back closes the drawer, then leaves the record, then returns to Dashboard, then exits.
  Future<void> _handleBack() async {
    final scaffold = _scaffold.currentState;
    if (scaffold?.isDrawerOpen ?? false) {
      scaffold?.closeDrawer();
      return;
    }
    final navigator = _navigator(_current).currentState;
    if (navigator != null && await navigator.maybePop()) return;
    if (_current != 'dashboard') {
      _open('dashboard');
      return;
    }
    await SystemNavigator.pop();
  }

  Widget _content() => ShellScope(
    open: _open,
    child: IndexedStack(
      index: _opened.indexOf(_current),
      children: [
        for (final id in _opened)
          Navigator(
            key: _navigator(id),
            onGenerateRoute: (_) => MaterialPageRoute<void>(
              builder: (_) => workspaceFor(id, widget.services, _filters[id] ?? const {}),
            ),
          ),
      ],
    ),
  );

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, constraints) {
      final wide = constraints.maxWidth >= 1100;
      final phone = constraints.maxWidth < 700;
      final compact = !phone && (!wide || _collapsed);
      final side = _Navigation(
        current: _current,
        compact: compact,
        onSelect: _open,
        onLogout: _logout,
        onToggle: wide ? () => setState(() => _collapsed = !_collapsed) : null,
      );
      return PopScope(
        canPop: false,
        onPopInvokedWithResult: (didPop, _) async {
          if (didPop) return;
          await _handleBack();
        },
        child: Scaffold(
          key: _scaffold,
          appBar: phone
              ? AppBar(
                  title: Text(screenById(_current).title),
                  leading: IconButton(
                    tooltip: 'Open navigation',
                    icon: const Icon(Icons.menu),
                    onPressed: () => _scaffold.currentState?.openDrawer(),
                  ),
                )
              : null,
          drawer: phone ? Drawer(width: 300, child: side) : null,
          body: SafeArea(
            top: !phone,
            child: Row(
              children: [
                if (!phone) side,
                Expanded(child: _content()),
              ],
            ),
          ),
        ),
      );
    },
  );
}

class _Navigation extends StatelessWidget {
  const _Navigation({
    required this.current,
    required this.compact,
    required this.onSelect,
    required this.onLogout,
    this.onToggle,
  });

  final String current;
  final bool compact;
  final ValueChanged<String> onSelect;
  final VoidCallback onLogout;
  final VoidCallback? onToggle;

  Widget _brand() {
    const icon = Icon(Icons.admin_panel_settings_outlined, color: Colors.white);
    final toggle = onToggle == null
        ? null
        : IconButton(
            tooltip: compact ? 'Expand navigation' : 'Collapse navigation',
            onPressed: onToggle,
            icon: Icon(compact ? Icons.chevron_right : Icons.chevron_left, color: Colors.white70),
          );
    if (compact) return Column(children: [icon, ?toggle]);
    return Row(
      children: [
        icon,
        const SizedBox(width: Space.sm),
        const Expanded(
          child: Text(
            'STrading Super Admin',
            style: TextStyle(color: Colors.white, fontWeight: FontWeight.w700, fontSize: 15),
          ),
        ),
        ?toggle,
      ],
    );
  }

  @override
  Widget build(BuildContext context) => Container(
    width: compact ? 68 : 272,
    color: Palette.cyprusDeep,
    child: SafeArea(
      right: false,
      child: Column(
        children: [
          Padding(padding: const EdgeInsets.all(Space.md), child: _brand()),
          Expanded(
            child: ListView(
              padding: const EdgeInsets.symmetric(horizontal: Space.sm),
              children: [
                for (final entry in navigationGroups.entries) ...[
                  if (!compact)
                    Padding(
                      padding: const EdgeInsets.fromLTRB(Space.sm, Space.md, 0, Space.xs),
                      child: Text(
                        entry.key,
                        style: const TextStyle(
                          color: Colors.white60,
                          fontSize: 11,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                  for (final screen in entry.value)
                    _Item(
                      id: screen.id,
                      title: screen.title,
                      active: screen.id == current,
                      compact: compact,
                      onTap: () => onSelect(screen.id),
                    ),
                ],
              ],
            ),
          ),
          const Divider(color: Colors.white24, height: 1),
          _Item(
            id: 'logout',
            title: 'Log out',
            active: false,
            compact: compact,
            icon: Icons.logout,
            onTap: onLogout,
          ),
        ],
      ),
    ),
  );
}

class _Item extends StatelessWidget {
  const _Item({
    required this.id,
    required this.title,
    required this.active,
    required this.compact,
    required this.onTap,
    this.icon,
  });

  final String id;
  final String title;
  final bool active;
  final bool compact;
  final VoidCallback onTap;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    final color = active ? Colors.white : Colors.white70;
    final row = Semantics(
      container: true,
      selected: active,
      button: true,
      label: title,
      onTap: onTap,
      excludeSemantics: true,
      child: Material(
        color: active ? Colors.white.withValues(alpha: 0.14) : Colors.transparent,
        borderRadius: const BorderRadius.all(Radius.circular(8)),
        child: InkWell(
          borderRadius: const BorderRadius.all(Radius.circular(8)),
          onTap: onTap,
          child: Padding(
            padding: EdgeInsets.symmetric(horizontal: compact ? 12 : Space.md, vertical: 11),
            child: Row(
              mainAxisSize: compact ? MainAxisSize.min : MainAxisSize.max,
              children: [
                Icon(icon ?? _icons[id] ?? Icons.circle_outlined, size: 20, color: color),
                if (!compact) ...[
                  const SizedBox(width: Space.md),
                  Expanded(
                    child: Text(
                      title,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        color: color,
                        fontSize: 14,
                        fontWeight: active ? FontWeight.w600 : FontWeight.w400,
                      ),
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 1),
      child: compact ? Tooltip(message: title, child: row) : row,
    );
  }
}
