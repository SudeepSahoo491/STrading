/// The command centre after sign-in. Every number is the server's. Counters the server does not
/// offer are shown as live record lists instead, never estimated.
library;

import 'package:flutter/material.dart';

import '../design/theme.dart';
import '../design/widgets.dart';
import 'catalog.dart';
import 'generic_pages.dart';
import 'shell.dart';

const ListSpec _ordersUnderReview = ListSpec(
  'Orders under review',
  '/v1/admin/orders?status=UNDER_REVIEW&limit=5',
  columns: ['order_id', 'status', 'amount', 'created_at'],
  openScreen: 'order',
  openParam: 'order_id',
  openKey: 'order_id',
  emptyMessage: 'No orders are under review.',
);
const ListSpec _openReports = ListSpec(
  'Open product reports',
  '/v1/admin/reports?status=OPEN&limit=5',
  columns: ['report_id', 'status', 'category', 'created_at'],
  emptyMessage: 'No open product reports.',
);
const ListSpec _recentActivity = ListSpec(
  'Recent admin activity',
  '/v1/admin/audit?limit=6',
  columns: ['action', 'actor_type', 'resource_id', 'created_at'],
  emptyMessage: 'No activity recorded yet.',
);

class DashboardPage extends StatefulWidget {
  const DashboardPage({required this.services, super.key});

  final AppServices services;

  @override
  State<DashboardPage> createState() => _DashboardPageState();
}

class _DashboardPageState extends State<DashboardPage> {
  int _generation = 0;

  void _go(String id, [Map<String, String> filters = const {}]) =>
      ShellScope.maybeOf(context)?.open(id, filters: filters);

  Widget _card(
    Map<String, dynamic> data,
    String key,
    String label,
    IconData icon,
    String target, [
    Map<String, String> filters = const {},
  ]) {
    final count = data[key] as int? ?? 0;
    return SummaryCard(
      label: label,
      value: '$count',
      icon: icon,
      tone: count > 0 ? Tone.warn : Tone.good,
      onTap: () => _go(target, filters),
    );
  }

  Widget _section(String title, ListSpec spec) => Padding(
    padding: const EdgeInsets.only(bottom: Space.md),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(title, style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: Space.sm),
        ListCard(
          key: ValueKey('${spec.path}-$_generation'),
          spec: spec,
          services: widget.services,
          params: const {},
        ),
      ],
    ),
  );

  Widget _health() => RecordLoader(
    key: ValueKey('health-$_generation'),
    path: screenById('health').objects.single.path,
    services: widget.services,
    rows: 2,
    builder: (context, health, _) {
      final ready = health['ready'] == true;
      final failing = health['outbox_failing'] as int? ?? 0;
      return SummaryCard(
        label: 'System health. ${health['outbox_pending']} outbox items pending, $failing failing.',
        value: ready ? 'Ready' : 'Not ready',
        icon: Icons.monitor_heart_outlined,
        tone: ready && failing == 0 ? Tone.good : Tone.bad,
        onTap: () => _go('health'),
      );
    },
  );

  @override
  Widget build(BuildContext context) {
    final services = widget.services;
    return WorkspacePage(
      title: 'Dashboard',
      subtitle: 'What needs you now.',
      actions: [
        IconButton(
          onPressed: () => setState(() => _generation += 1),
          icon: const Icon(Icons.refresh),
          tooltip: 'Refresh',
        ),
      ],
      children: [
        RecordLoader(
          key: ValueKey('counts-$_generation'),
          path: screenById('dashboard').objects.single.path,
          services: services,
          builder: (context, data, _) => Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              ResponsiveGrid(
                minCell: 165,
                children: [
                  _card(
                    data,
                    'payment_reviews_open',
                    'Open payment reviews',
                    Icons.fact_check_outlined,
                    'verification',
                  ),
                  _card(
                    data,
                    'refunds_open',
                    'Open refunds and disputes',
                    Icons.currency_exchange_outlined,
                    'refunds',
                  ),
                  _card(
                    data,
                    'tickets_open',
                    'Open tickets',
                    Icons.support_agent_outlined,
                    'support',
                  ),
                  _card(
                    data,
                    'restricted_accounts',
                    'Accounts not active',
                    Icons.ac_unit_outlined,
                    'freezes',
                  ),
                  _card(
                    data,
                    'risk_reviews_open',
                    'Open risk reviews',
                    Icons.shield_outlined,
                    'fraud',
                  ),
                  _card(
                    data,
                    'interventions_open',
                    'Accounts at the behaviour floor',
                    Icons.psychology_outlined,
                    'behaviour',
                  ),
                  _card(
                    data,
                    'referral_accountability_open',
                    'Referral accountability cases',
                    Icons.account_tree_outlined,
                    'referrals',
                  ),
                  _card(
                    data,
                    'products_awaiting_moderation',
                    'Products awaiting moderation',
                    Icons.verified_user_outlined,
                    'moderation',
                    const {'moderation_status': 'PENDING'},
                  ),
                  _card(
                    data,
                    'staff_awaiting_approval',
                    'Staff awaiting approval',
                    Icons.badge_outlined,
                    'staff',
                  ),
                  if (data['first_1000_remaining'] != null)
                    SummaryCard(
                      // The real size (10,000, D-124) is staff-only; users see "first 1000".
                      label: data['first_1000_total'] == null
                          ? 'Welcome bonus slots left'
                          : 'Welcome bonus slots left of ${data['first_1000_total']}',
                      value: '${data['first_1000_remaining']}',
                      icon: Icons.card_giftcard_outlined,
                    ),
                ],
              ),
            ],
          ),
        ),
        const SizedBox(height: Space.md),
        _health(),
        const SizedBox(height: Space.lg),
        Text('Quick actions', style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: Space.sm),
        Wrap(
          spacing: Space.sm,
          runSpacing: Space.sm,
          children: [
            OutlinedButton(onPressed: () => _go('users'), child: const Text('Find a user')),
            OutlinedButton(
              onPressed: () => _go('capacity'),
              child: const Text('Record an Adjustment'),
            ),
            OutlinedButton(onPressed: () => _go('freezes'), child: const Text('Freezes & Blocks')),
            OutlinedButton(onPressed: () => _go('messages'), child: const Text('Message Box')),
          ],
        ),
        const SizedBox(height: Space.lg),
        _section('Orders needing attention', _ordersUnderReview),
        _section('Open product reports', _openReports),
        _section('Recent admin activity', _recentActivity),
      ],
    );
  }
}
