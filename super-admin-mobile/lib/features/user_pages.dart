/// A user's whole record, the controlled balance change, and the two workspaces that start from
/// choosing a user. Nothing here shows secrets: phone numbers stay masked until the audited
/// reveal, and the server decides every figure.
library;

import 'package:flutter/material.dart';

import '../core/session.dart';
import '../design/theme.dart';
import '../design/widgets.dart';
import 'catalog.dart';
import 'control_pages.dart';
import 'flow_steps.dart';
import 'generic_pages.dart';
import 'record_pages.dart';

ListSpec userList(String title) =>
    screenById('user').lists.firstWhere((list) => list.title == title);

class UserPage extends StatelessWidget {
  const UserPage({required this.userId, required this.services, super.key});

  final String userId;
  final AppServices services;

  @override
  Widget build(BuildContext context) {
    final params = {'user_id': userId};
    final spec = screenById('user');
    Widget list(String title) =>
        ListCard(spec: userList(title), services: services, params: params);
    return RecordPage(
      title: 'User',
      subtitle: userId,
      services: services,
      path: fillPath(spec.objects.single.path, params),
      actions: (user, reload) => [
        ActionBar(
          actions: [
            for (final action in spec.actions)
              if (action.appliesTo(user)) action,
          ],
          services: services,
          params: params,
          onDone: reload,
          extra: [
            for (final action in freezeActionsFor('USER', '${user['status']}'))
              (
                freezeLabel('USER', action),
                (context) => openFreeze(
                  context,
                  services: services,
                  subjectType: 'USER',
                  subjectId: userId,
                  action: action,
                  currentState: humanize('${user['status']}'),
                ),
              ),
          ],
        ),
      ],
      body: (user, reload) => [
        WorkspaceTabs(
          labels: const [
            'Overview',
            'History',
            'Orders',
            'Listings',
            'Behaviour',
            'Referrals',
            'Licences',
            'Support',
          ],
          pages: [
            (_) => _Overview(user: user, services: services, onChanged: reload),
            (_) => WorkspaceTabs(
              labels: const ['Income', 'Expense', 'Rewards', 'Commissions', 'Adjustments'],
              pages: [
                (_) => list('Income'),
                (_) => list('Expense'),
                (_) => list('Rewards'),
                (_) => list('Commissions'),
                (_) => list('Recorded adjustments'),
              ],
            ),
            (_) => list('Orders'),
            (_) => list('Listings'),
            (_) => list('Behaviour'),
            (_) => list('Referrals'),
            (_) => Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                list('Licences'),
                const SizedBox(height: Space.md),
                list('Owned Things'),
              ],
            ),
            (_) => list('Support tickets'),
          ],
        ),
      ],
    );
  }
}

class _Fact extends StatelessWidget {
  const _Fact(this.label, this.value, {this.onTap});

  final String label;
  final String value;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) => InkWell(
    onTap: onTap,
    child: Padding(
      padding: const EdgeInsets.symmetric(vertical: Space.xs),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label, style: Theme.of(context).textTheme.labelMedium),
          const SizedBox(height: 2),
          Text(value, style: Theme.of(context).textTheme.titleSmall),
        ],
      ),
    ),
  );
}

class _Overview extends StatelessWidget {
  const _Overview({required this.user, required this.services, required this.onChanged});

  final Map<String, dynamic> user;
  final AppServices services;
  final VoidCallback onChanged;

  @override
  Widget build(BuildContext context) {
    final capacity = user['capacity'] as Map<String, dynamic>;
    final restrictions = rowsOf(user['restrictions']);
    final milestones = rowsOf(user['milestones']);
    final referrer = user['referrer_user_id'] as String?;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Section(
          title: '${user['username']}',
          child: ResponsiveGrid(
            minCell: 180,
            children: [
              _Fact('Status', displayField('status', user['status'])),
              _Fact('Phone', '••••${user['phone_last4']}'),
              _Fact('Registered', displayValue(user['created_at'])),
              _Fact('Behaviour', '${user['behaviour_points']}'),
              _Fact(
                'Selling capacity',
                displayValue(capacity['recorded_total']),
                onTap: () async {
                  await Navigator.of(context).push(
                    MaterialPageRoute<void>(
                      builder: (_) => CapacityPage(
                        userId: '${user['user_id']}',
                        username: '${user['username']}',
                        services: services,
                      ),
                    ),
                  );
                  onChanged();
                },
              ),
              _Fact('Purchase rewards', displayValue(user['purchase_rewards_total'])),
              _Fact('Referral commission', displayValue(user['commission_total'])),
              _Fact('Orders bought', '${user['orders_as_buyer']}'),
              _Fact('Orders sold', '${user['orders_as_seller']}'),
              _Fact('Direct referrals', '${user['direct_referrals']}'),
              _Fact('Licences', '${user['licences']}'),
              _Fact('Owned Things', '${user['owned_items']}'),
              _Fact('Open tickets', '${user['open_tickets']}'),
              _Fact('Outstanding penalty', displayValue(user['outstanding_penalty'])),
              _Fact('Refund obligation', displayValue(user['refund_obligation'])),
              _Fact('Phone blocked', displayValue(user['phone_blocked'])),
              if (referrer != null)
                RecordLink(
                  label: 'Referred by',
                  id: referrer,
                  onTap: () => openRecord(context, 'user', services, {'user_id': referrer}),
                ),
            ],
          ),
        ),
        Section(
          title: 'Active restrictions',
          child: restrictions.isEmpty
              ? const Text('This account has no active restriction.')
              : RecordTable(
                  columns: const ['source', 'case_type', 'reason', 'created_at'],
                  rows: restrictions,
                ),
        ),
        if (milestones.isNotEmpty)
          Section(
            title: 'Referral milestones claimed',
            child: RecordTable(
              columns: const ['milestone_code', 'amount', 'claimed_at'],
              rows: milestones,
            ),
          ),
      ],
    );
  }
}

/// The controlled balance change: the private override (D-084), a signed delta only. The server
/// computes the result; the figure shown before confirming is a preview and is labelled so.
class CapacityPage extends StatefulWidget {
  const CapacityPage({
    required this.userId,
    required this.username,
    required this.services,
    super.key,
  });

  final String userId;
  final String username;
  final AppServices services;

  @override
  State<CapacityPage> createState() => _CapacityPageState();
}

class _CapacityPageState extends State<CapacityPage> {
  final _amount = TextEditingController();
  final _reason = TextEditingController();
  final _key = FormKey();
  int _generation = 0;
  bool _decrease = false;
  bool _busy = false;
  String? _error;
  Map<String, dynamic>? _confirmed;

  ActionSpec get _action => screenById(
    'overrides',
  ).actions.firstWhere((action) => action.path.endsWith('/private-overrides'));

  @override
  void dispose() {
    _amount.dispose();
    _reason.dispose();
    super.dispose();
  }

  int? get _delta {
    final amount = parseRupees(_amount.text);
    if (amount == null || amount == 0) return null;
    return _decrease ? -amount : amount;
  }

  Future<void> _review(Map<String, dynamic> capacity) async {
    final delta = _delta;
    final reason = _reason.text.trim();
    if (delta == null) {
      setState(() => _error = 'Enter an amount like 1250.50.');
      return;
    }
    if (reason.isEmpty) {
      setState(() => _error = 'Enter a reason.');
      return;
    }
    final current = (capacity['effective_total'] as Map<String, dynamic>)['amount_paise'] as int;
    final yes = await confirmAction(
      context,
      title: 'Confirm this change',
      confirm: 'Apply change',
      message:
          'User: ${widget.username} (${widget.userId})\n'
          'Current: ${displayValue(capacity['effective_total'])}\n'
          'Change: ${delta < 0 ? '-' : '+'}${formatPaise(delta.abs())}\n'
          'Result: ${formatPaise(current + delta)}\n\n'
          'Reason: $reason',
    );
    if (!yes) return;
    final body = {'user_id': widget.userId, 'amount_paise': delta, 'reason': reason};
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final result = await widget.services.session.call(
        _action.method,
        _action.path,
        body: body,
        headers: {'Idempotency-Key': _key.keyFor(body)},
      );
      if (!mounted) return;
      _amount.clear();
      _reason.clear();
      _key.reset();
      setState(() {
        _confirmed = result;
        _generation += 1;
      });
    } on SessionEnded {
      return;
    } on Object catch (error) {
      if (mounted) setState(() => _error = friendly(error));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Widget _form(Map<String, dynamic> capacity) {
    final delta = _delta;
    final current = (capacity['effective_total'] as Map<String, dynamic>)['amount_paise'] as int;
    final pooled = capacity['model'] == 'POOLED';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Section(
          title: 'Current selling capacity',
          child: ValueView(
            pick(capacity, const [
              'effective_total',
              'recorded_total',
              'private_overrides_total',
              'model',
            ]),
          ),
        ),
        if (!pooled)
          const Padding(
            padding: EdgeInsets.only(bottom: Space.md),
            child: Text(
              'Pooled capacity is switched off until legal approval, so this total does not '
              'raise a listing limit yet.',
            ),
          ),
        Section(
          title: 'Change',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              SegmentedButton<bool>(
                segments: const [
                  ButtonSegment(value: false, label: Text('Increase')),
                  ButtonSegment(value: true, label: Text('Decrease')),
                ],
                selected: {_decrease},
                onSelectionChanged: (value) => setState(() => _decrease = value.first),
              ),
              const SizedBox(height: Space.md),
              TextField(
                controller: _amount,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                decoration: const InputDecoration(labelText: 'Amount (₹)'),
                onChanged: (_) => setState(() {}),
              ),
              const SizedBox(height: Space.md),
              TextField(
                controller: _reason,
                minLines: 2,
                maxLines: 4,
                maxLength: 2000,
                decoration: const InputDecoration(labelText: 'Reason'),
              ),
              if (delta != null)
                Padding(
                  padding: const EdgeInsets.only(bottom: Space.md),
                  child: Text(
                    'Proposed result: ${formatPaise(current + delta)}. The server confirms the '
                    'final figure.',
                    style: Theme.of(context).textTheme.titleSmall,
                  ),
                ),
              Text(
                'This is a private override. It changes this user\'s selling capacity at once. '
                'It is a listing limit, never cash. It does not appear in the user\'s Balance '
                'Record or any ordinary admin history. A tamper-evident security record is kept '
                'and can never be deleted; the change can be revoked from Record an Adjustment.',
                style: Theme.of(context).textTheme.bodySmall,
              ),
              const SizedBox(height: Space.md),
              Align(
                alignment: Alignment.centerRight,
                child: FilledButton(
                  onPressed: _busy ? null : () => _review(capacity),
                  child: const Text('Review change'),
                ),
              ),
              if (_busy) const LinearProgressIndicator(minHeight: 2),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.only(top: Space.sm),
                  child: Text(_error!, style: const TextStyle(color: Palette.danger)),
                ),
            ],
          ),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final confirmed = _confirmed;
    final object = screenById('overrides').objects.firstWhere((o) => o.path.endsWith('/capacity'));
    return WorkspacePage(
      title: 'Selling capacity',
      subtitle: '${widget.username} · ${widget.userId}',
      children: [
        if (confirmed != null)
          Section(
            title: 'Confirmed by the server',
            child: ValueView(pick(confirmed, const ['previous_total', 'new_total', 'override_id'])),
          ),
        RecordLoader(
          key: ValueKey(_generation),
          path: fillPath(object.path, {'user_id': widget.userId}),
          services: widget.services,
          builder: (context, capacity, _) => _form(capacity),
        ),
      ],
    );
  }
}

/// Chooses a user, then shows that user's part of a workspace.
class UserScopedPanel extends StatefulWidget {
  const UserScopedPanel({required this.services, required this.builder, super.key});

  final AppServices services;
  final Widget Function(BuildContext context, Map<String, dynamic> user) builder;

  @override
  State<UserScopedPanel> createState() => _UserScopedPanelState();
}

class _UserScopedPanelState extends State<UserScopedPanel> {
  Map<String, dynamic>? _user;

  @override
  Widget build(BuildContext context) {
    final user = _user;
    if (user == null) {
      return ListCard(
        spec: screenById('users').lists.single,
        services: widget.services,
        params: const {},
        onOpen: (row) => setState(() => _user = row),
      );
    }
    final id = '${user['user_id']}';
    return RecordLoader(
      key: ValueKey(id),
      path: fillPath(screenById('user').objects.single.path, {'user_id': id}),
      services: widget.services,
      builder: (context, detail, _) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Wrap(
            spacing: Space.sm,
            runSpacing: Space.sm,
            children: [
              OutlinedButton(
                onPressed: () => setState(() => _user = null),
                child: const Text('Choose another user'),
              ),
              OutlinedButton(
                onPressed: () => openRecord(context, 'user', widget.services, {'user_id': id}),
                child: const Text('Open full profile'),
              ),
            ],
          ),
          const SizedBox(height: Space.md),
          widget.builder(context, detail),
        ],
      ),
    );
  }
}

class BehaviourPage extends StatelessWidget {
  const BehaviourPage({required this.services, super.key});

  final AppServices services;

  @override
  Widget build(BuildContext context) {
    final spec = screenById('behaviour');
    return WorkspacePage(
      title: spec.title,
      subtitle: 'The server sets every point. Choose a user to read their record.',
      children: [
        WorkspaceTabs(
          labels: const ['By user', 'Intervention cases'],
          pages: [
            (_) => UserScopedPanel(
              services: services,
              builder: (context, user) => Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Section(
                    title: '${user['username']}',
                    child: ValueView(pick(user, const ['behaviour_points', 'status'])),
                  ),
                  Section(
                    title: 'Active restrictions',
                    child: rowsOf(user['restrictions']).isEmpty
                        ? const Text('This account has no active restriction.')
                        : RecordTable(
                            columns: const ['source', 'case_type', 'reason', 'created_at'],
                            rows: rowsOf(user['restrictions']),
                          ),
                  ),
                  ListCard(
                    spec: userList('Behaviour'),
                    services: services,
                    params: {'user_id': '${user['user_id']}'},
                  ),
                ],
              ),
            ),
            (_) => ListCard(
              spec: spec.lists.first,
              services: services,
              params: const {},
              rowActions: spec.actions,
            ),
          ],
        ),
      ],
    );
  }
}

class ReferralsPage extends StatelessWidget {
  const ReferralsPage({required this.services, super.key});

  final AppServices services;

  @override
  Widget build(BuildContext context) {
    final spec = screenById('referrals');
    return WorkspacePage(
      title: spec.title,
      subtitle: 'Search by user ID or username. The server has no phone or referral code search.',
      children: [
        WorkspaceTabs(
          labels: const ['By user', 'Accountability cases'],
          pages: [
            (_) => UserScopedPanel(
              services: services,
              builder: (context, user) {
                final id = '${user['user_id']}';
                final referrer = user['referrer_user_id'] as String?;
                return Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Section(
                      title: '${user['username']}',
                      child: Wrap(
                        spacing: Space.xl,
                        runSpacing: Space.sm,
                        children: [
                          _Fact('Direct referrals', '${user['direct_referrals']}'),
                          _Fact('Referral commission', displayValue(user['commission_total'])),
                          if (referrer == null)
                            const _Fact('Referred by', 'Nobody')
                          else
                            RecordLink(
                              label: 'Referred by',
                              id: referrer,
                              onTap: () =>
                                  openRecord(context, 'user', services, {'user_id': referrer}),
                            ),
                        ],
                      ),
                    ),
                    ListCard(
                      spec: userList('Referrals'),
                      services: services,
                      params: {'user_id': id},
                    ),
                    const SizedBox(height: Space.md),
                    ListCard(
                      spec: userList('Commissions'),
                      services: services,
                      params: {'user_id': id},
                    ),
                  ],
                );
              },
            ),
            (_) => ListCard(
              spec: spec.lists.first,
              services: services,
              params: const {},
              rowActions: spec.actions,
            ),
          ],
        ),
      ],
    );
  }
}
