/// The workspaces with their own workflow: Freezes & Blocks, Record an Adjustment, Audit Log,
/// Configuration, Rewards and Message Box. Every figure comes from the server and every change
/// goes through its audited route with a reason and a confirmation.
library;

import 'package:flutter/material.dart';

import '../core/session.dart';
import '../design/theme.dart';
import '../design/widgets.dart';
import 'catalog.dart';
import 'flow_steps.dart';
import 'generic_pages.dart';
import 'record_pages.dart';

// ---- Freezes & Blocks ---------------------------------------------------------------------------
const Map<String, String> _freezeEffects = {
  'USER.FREEZE':
      'Financial actions stop. Sign-in, history, rewards, commission and help stay available.',
  'USER.UNFREEZE':
      'Lifts the admin freeze. The account stays frozen while another restriction '
      'applies.',
  'USER.BLOCK': 'The account is blocked until unblocked. This is reversible.',
  'USER.UNBLOCK': 'The account returns to active, or to frozen while a restriction applies.',
  'ORDER.FREEZE': 'The order and its settlement are held. Nothing completes while frozen.',
  'ORDER.UNFREEZE': 'The order returns to the state it was frozen from.',
  'SETTLEMENT.FREEZE': 'The order and its settlement are held. Nothing completes while frozen.',
  'SETTLEMENT.UNFREEZE': 'The order returns to the state it was frozen from.',
  'LISTING.FREEZE': 'The listing leaves sale. This action cannot unfreeze it.',
  'REFERRAL_CODE.BLOCK': 'New referrals through this user\'s link stop.',
  'REFERRAL_CODE.UNBLOCK': 'This user\'s referral link works again.',
};

/// The actions the server accepts for a subject in this state. It still decides.
List<String> freezeActionsFor(String subjectType, String status) => switch (subjectType) {
  'USER' => switch (status) {
    'ACTIVE' => const ['FREEZE', 'BLOCK'],
    'FROZEN' => const ['UNFREEZE', 'BLOCK'],
    'BLOCKED' => const ['UNBLOCK'],
    _ => const [],
  },
  'ORDER' => switch (status) {
    'AWAITING_BUYER_EVIDENCE' ||
    'AWAITING_SELLER_EVIDENCE' ||
    'VERIFYING' ||
    'UNDER_REVIEW' => const ['FREEZE'],
    'FROZEN' => const ['UNFREEZE'],
    _ => const [],
  },
  'LISTING' => status == 'PUBLISHED' || status == 'PENDING_CONTROLS' ? const ['FREEZE'] : const [],
  _ => const [],
};

String freezeLabel(String subjectType, String action) {
  final noun = switch (subjectType) {
    'USER' => 'account',
    'ORDER' => 'order',
    'LISTING' => 'listing',
    _ => 'referral link',
  };
  return '${humanize(action)} $noun';
}

Future<bool> openFreeze(
  BuildContext context, {
  required AppServices services,
  required String subjectType,
  required String subjectId,
  required String action,
  required String currentState,
}) => openAction(
  context,
  spec: screenById('freezes').actions.single,
  services: services,
  title: freezeLabel(subjectType, action),
  prefill: {'subject_type': subjectType, 'subject_id': subjectId, 'action': action},
  summary: [
    ('Target', subjectId),
    ('Current state', currentState),
    ('Effect', _freezeEffects['$subjectType.$action'] ?? ''),
  ],
);

class FreezesPage extends StatelessWidget {
  const FreezesPage({required this.services, this.filters = const {}, super.key});

  final AppServices services;
  final Map<String, String> filters;

  Future<void> _open(
    BuildContext context,
    String subjectType,
    Map<String, dynamic> row,
    String idKey,
    VoidCallback? fullRecord,
  ) => showPanel<void>(
    context,
    (sheet) => SingleChildScrollView(
      padding: const EdgeInsets.all(Space.lg),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: [
          Text('${row[idKey]}', style: Theme.of(sheet).textTheme.titleLarge),
          const SizedBox(height: Space.md),
          ValueView(row),
          const SizedBox(height: Space.sm),
          for (final action in freezeActionsFor(subjectType, '${row['status']}'))
            Padding(
              padding: const EdgeInsets.only(top: Space.sm),
              child: OutlinedButton(
                onPressed: () async {
                  final done = await openFreeze(
                    sheet,
                    services: services,
                    subjectType: subjectType,
                    subjectId: '${row[idKey]}',
                    action: action,
                    currentState: humanize('${row['status']}'),
                  );
                  if (done && sheet.mounted) Navigator.of(sheet).pop();
                },
                child: Text(freezeLabel(subjectType, action)),
              ),
            ),
          if (fullRecord != null)
            Padding(
              padding: const EdgeInsets.only(top: Space.sm),
              child: TextButton(
                onPressed: () {
                  Navigator.of(sheet).pop();
                  fullRecord();
                },
                child: const Text('Open full record and reasons'),
              ),
            ),
        ],
      ),
    ),
  );

  @override
  Widget build(BuildContext context) {
    final spec = screenById('freezes');
    final freeze = spec.actions.single;
    final status = {'status': filters['status'] ?? 'FROZEN'};
    return WorkspacePage(
      title: spec.title,
      subtitle: spec.note,
      actions: [
        OutlinedButton(
          onPressed: () => openAction(context, spec: freeze, services: services),
          child: const Text('New freeze or block'),
        ),
      ],
      children: [
        WorkspaceTabs(
          labels: const ['Accounts', 'Orders and settlements', 'Listings', 'Referral links'],
          pages: [
            (context) => ListCard(
              spec: spec.lists[0],
              services: services,
              params: const {},
              filters: status,
              onOpen: (row) => _open(context, 'USER', row, 'user_id', () {
                openRecord(context, 'user', services, {'user_id': '${row['user_id']}'});
              }),
            ),
            (context) => ListCard(
              spec: spec.lists[1],
              services: services,
              params: const {},
              filters: const {'status': 'FROZEN'},
              onOpen: (row) => _open(context, 'ORDER', row, 'order_id', () {
                openRecord(context, 'order', services, {'order_id': '${row['order_id']}'});
              }),
            ),
            (context) => ListCard(
              spec: spec.lists[2],
              services: services,
              params: const {},
              filters: const {'status': 'FROZEN'},
              onOpen: (row) => _open(context, 'LISTING', row, 'listing_id', null),
            ),
            (context) => Section(
              title: 'Referral links',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  const Text(
                    'The server has no list of blocked referral links. Enter the referrer\'s '
                    'user ID to block or unblock a link.',
                  ),
                  const SizedBox(height: Space.md),
                  Wrap(
                    spacing: Space.sm,
                    children: [
                      for (final action in const ['BLOCK', 'UNBLOCK'])
                        OutlinedButton(
                          onPressed: () => openAction(
                            context,
                            spec: freeze,
                            services: services,
                            title: freezeLabel('REFERRAL_CODE', action),
                            prefill: {'subject_type': 'REFERRAL_CODE', 'action': action},
                            summary: [('Effect', _freezeEffects['REFERRAL_CODE.$action']!)],
                          ),
                          child: Text(freezeLabel('REFERRAL_CODE', action)),
                        ),
                    ],
                  ),
                ],
              ),
            ),
          ],
        ),
      ],
    );
  }
}

// ---- Record an Adjustment -----------------------------------------------------------------------
class AdjustmentPage extends StatelessWidget {
  const AdjustmentPage({required this.services, super.key});

  final AppServices services;

  @override
  Widget build(BuildContext context) {
    final spec = screenById('capacity');
    return WorkspacePage(
      title: spec.title,
      subtitle: spec.note,
      children: [
        WorkspaceTabs(
          labels: const ['New adjustment', 'History', 'Private overrides'],
          pages: [
            (_) => _AdjustmentForm(services: services),
            (_) => ListCard(
              spec: spec.lists.single,
              services: services,
              params: const {},
              rowActions: spec.actions,
            ),
            (_) => _OverrideRecords(services: services),
          ],
        ),
      ],
    );
  }
}

class _AdjustmentForm extends StatefulWidget {
  const _AdjustmentForm({required this.services});

  final AppServices services;

  @override
  State<_AdjustmentForm> createState() => _AdjustmentFormState();
}

class _AdjustmentFormState extends State<_AdjustmentForm> {
  final _user = TextEditingController();
  final _amount = TextEditingController();
  final _case = TextEditingController();
  final _reason = TextEditingController();
  final _key = FormKey();
  Map<String, dynamic>? _target;
  Map<String, dynamic>? _confirmed;
  String _kind = 'DELTA';
  bool _decrease = false;
  bool _busy = false;
  String? _error;

  ActionSpec get _action =>
      screenById('capacity').actions.firstWhere((a) => a.path.endsWith('/adjustments'));

  @override
  void dispose() {
    _user.dispose();
    _amount.dispose();
    _case.dispose();
    _reason.dispose();
    super.dispose();
  }

  Future<void> _lookUp() async {
    final id = _user.text.trim();
    if (id.isEmpty) {
      setState(() => _error = 'Enter the user ID.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _target = null;
    });
    try {
      final path = fillPath(screenById('user').objects.single.path, {'user_id': id});
      final user = await widget.services.session.call('GET', path);
      if (mounted) setState(() => _target = user);
    } on SessionEnded {
      return;
    } on Object catch (error) {
      if (mounted) setState(() => _error = friendly(error));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _submit() async {
    final target = _target;
    if (target == null) {
      setState(() => _error = 'Look up the user first.');
      return;
    }
    final amount = parseRupees(_amount.text);
    final reference = _case.text.trim();
    final reason = _reason.text.trim();
    // D-153 (owner): the case ID and the message are optional.
    final String? problem = amount == null || (_kind == 'DELTA' && amount == 0)
        ? 'Enter an amount like 1250.50.'
        : reference.isNotEmpty && reference.length < 8
        ? 'Check the case or ticket ID, or leave it empty.'
        : null;
    if (problem != null) {
      setState(() => _error = problem);
      return;
    }
    final signed = _kind == 'DELTA' && _decrease ? -amount! : amount!;
    final capacity = target['capacity'] as Map<String, dynamic>;
    final current = (capacity['recorded_total'] as Map<String, dynamic>)['amount_paise'] as int;
    final result = _kind == 'DELTA' ? current + signed : signed;
    final yes = await confirmAction(
      context,
      title: 'Confirm this adjustment',
      confirm: 'Record adjustment',
      message:
          'User: ${target['username']} (${target['user_id']})\n'
          'Recorded capacity now: ${displayValue(capacity['recorded_total'])}\n'
          '${_kind == 'DELTA' ? 'Change' : 'Set to'}: ${formatPaise(signed)}\n'
          'Result: ${formatPaise(result)}\n'
          'Case: ${reference.isEmpty ? 'none' : reference}\n\n'
          '${reason.isEmpty ? 'No message: the user sees only the amount.' : 'Message for the user: $reason'}\n\n'
          'This is permanent history. The user sees it in their Balance Record.',
    );
    if (!yes) return;
    final body = {
      'user_id': target['user_id'],
      'kind': _kind,
      'amount_paise': signed,
      if (reference.isNotEmpty) 'case_id': reference,
      if (reason.isNotEmpty) 'reason': reason,
    };
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final done = await widget.services.session.call(
        _action.method,
        _action.path,
        body: body,
        headers: {'Idempotency-Key': _key.keyFor(body)},
      );
      if (!mounted) return;
      _amount.clear();
      _case.clear();
      _reason.clear();
      _key.reset();
      setState(() {
        _confirmed = done;
        _target = null;
      });
    } on SessionEnded {
      return;
    } on Object catch (error) {
      if (mounted) setState(() => _error = friendly(error));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final target = _target;
    final confirmed = _confirmed;
    final capacity = target?['capacity'] as Map<String, dynamic>?;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (confirmed != null)
          Section(title: 'Recorded by the server', child: ValueView(confirmed)),
        Section(
          title: 'Adjustment',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: _user,
                      decoration: const InputDecoration(labelText: 'User ID'),
                      onSubmitted: (_) => _lookUp(),
                    ),
                  ),
                  const SizedBox(width: Space.sm),
                  OutlinedButton(onPressed: _busy ? null : _lookUp, child: const Text('Look up')),
                ],
              ),
              if (target != null && capacity != null)
                Padding(
                  padding: const EdgeInsets.only(top: Space.sm),
                  child: Text(
                    '${target['username']}, ${displayField('status', target['status'])}. '
                    'Recorded capacity: ${displayValue(capacity['recorded_total'])}',
                  ),
                ),
              const SizedBox(height: Space.md),
              SegmentedButton<String>(
                segments: const [
                  ButtonSegment(value: 'DELTA', label: Text('Change by an amount')),
                  ButtonSegment(value: 'SET_TO_TARGET', label: Text('Set recorded total')),
                ],
                selected: {_kind},
                onSelectionChanged: (value) => setState(() => _kind = value.first),
              ),
              if (_kind == 'DELTA') ...[
                const SizedBox(height: Space.md),
                SegmentedButton<bool>(
                  segments: const [
                    ButtonSegment(value: false, label: Text('Increase')),
                    ButtonSegment(value: true, label: Text('Decrease')),
                  ],
                  selected: {_decrease},
                  onSelectionChanged: (value) => setState(() => _decrease = value.first),
                ),
              ],
              const SizedBox(height: Space.md),
              TextField(
                controller: _amount,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                decoration: const InputDecoration(labelText: 'Amount (₹)'),
              ),
              const SizedBox(height: Space.md),
              TextField(
                controller: _case,
                decoration: const InputDecoration(labelText: 'Case or ticket ID (optional)'),
              ),
              const SizedBox(height: Space.md),
              TextField(
                controller: _reason,
                minLines: 2,
                maxLines: 4,
                maxLength: 500,
                decoration: const InputDecoration(labelText: 'Message for the user (optional)'),
              ),
              Text(
                'Selling capacity is a listing limit, never cash. A recorded adjustment appears '
                'in the user\'s Balance Record, with your message if you write one. To make a '
                'private change, open the user and select their selling capacity.',
                style: Theme.of(context).textTheme.bodySmall,
              ),
              const SizedBox(height: Space.md),
              Align(
                alignment: Alignment.centerRight,
                child: FilledButton(
                  onPressed: _busy ? null : _submit,
                  child: const Text('Review adjustment'),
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
}

class _OverrideRecords extends StatefulWidget {
  const _OverrideRecords({required this.services});

  final AppServices services;

  @override
  State<_OverrideRecords> createState() => _OverrideRecordsState();
}

class _OverrideRecordsState extends State<_OverrideRecords> {
  int _generation = 0;

  ScreenSpec get _spec => screenById('overrides');

  Future<void> _act(BuildContext sheet, Map<String, dynamic> row, String action) async {
    final done = await openAction(
      sheet,
      spec: _spec.actions.firstWhere((a) => a.path.endsWith('/{action}')),
      services: widget.services,
      title: '${humanize(action.toUpperCase())} this record',
      params: {'override_id': '${row['override_id']}', 'action': action},
    );
    if (done && sheet.mounted) Navigator.of(sheet).pop();
    if (done && mounted) setState(() => _generation += 1);
  }

  Future<void> _open(Map<String, dynamic> row) => showPanel<void>(
    context,
    (sheet) => SingleChildScrollView(
      padding: const EdgeInsets.all(Space.lg),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: [
          Text('Private override', style: Theme.of(sheet).textTheme.titleLarge),
          const SizedBox(height: Space.md),
          ValueView(row),
          const SizedBox(height: Space.md),
          Wrap(
            spacing: Space.sm,
            runSpacing: Space.sm,
            children: [
              OutlinedButton(
                onPressed: () => _act(sheet, row, row['active'] == true ? 'revoke' : 'reinstate'),
                child: Text(row['active'] == true ? 'Revoke effect' : 'Reinstate effect'),
              ),
              OutlinedButton(
                onPressed: () => _act(sheet, row, row['hidden'] == true ? 'unhide' : 'hide'),
                child: Text(row['hidden'] == true ? 'Unhide record' : 'Hide record'),
              ),
            ],
          ),
          const SizedBox(height: Space.md),
          RecordLoader(
            path: fillPath(_spec.objects.firstWhere((o) => o.path.endsWith('/actions')).path, {
              'override_id': '${row['override_id']}',
            }),
            services: widget.services,
            rows: 2,
            builder: (context, data, _) => rowsOf(data['items']).isEmpty
                ? const Text('No later actions on this record.')
                : RecordTable(
                    columns: const ['action', 'reason', 'created_at'],
                    rows: rowsOf(data['items']),
                  ),
          ),
        ],
      ),
    ),
  );

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      _ChainCheck(
        title: 'Security chain',
        path: _spec.objects.firstWhere((o) => o.path.endsWith('/verify')).path,
        services: widget.services,
      ),
      ListCard(
        key: ValueKey(_generation),
        spec: _spec.lists.single,
        services: widget.services,
        params: const {},
        onOpen: _open,
      ),
    ],
  );
}

// ---- Audit Log ----------------------------------------------------------------------------------
/// Tamper check on demand. Whether entries can be read is a separate question.
/// Who switched maintenance on or off, when and why, newest first (D-119 item 5).
class _MaintenanceHistory extends StatefulWidget {
  const _MaintenanceHistory({required this.path, required this.services});

  final String path;
  final AppServices services;

  @override
  State<_MaintenanceHistory> createState() => _MaintenanceHistoryState();
}

class _MaintenanceHistoryState extends State<_MaintenanceHistory> {
  late Future<Map<String, dynamic>> _load = widget.services.session.call('GET', widget.path);

  void _retry() => setState(() => _load = widget.services.session.call('GET', widget.path));

  @override
  Widget build(BuildContext context) => Section(
    title: 'Maintenance history',
    child: FutureBuilder<Map<String, dynamic>>(
      future: _load,
      builder: (context, snapshot) {
        if (snapshot.hasError) {
          return LoadFailure(snapshot.error!, services: widget.services, retry: _retry);
        }
        final data = snapshot.data;
        if (data == null) return const LinearProgressIndicator(minHeight: 2);
        final history = rowsOf(data['history']);
        if (history.isEmpty) return const Text('Maintenance has never been switched on.');
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            for (final change in history)
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(change['active'] == true ? 'Switched on' : 'Switched off'),
                subtitle: Text(
                  [
                    displayValue(change['changed_at']),
                    'by ${change['changed_by']}',
                    'Reason: ${change['reason']}',
                    if ('${change['message'] ?? ''}'.isNotEmpty) 'Message: "${change['message']}"',
                  ].join(' · '),
                ),
              ),
          ],
        );
      },
    ),
  );
}

class _ChainCheck extends StatefulWidget {
  const _ChainCheck({required this.title, required this.path, required this.services});

  final String title;
  final String path;
  final AppServices services;

  @override
  State<_ChainCheck> createState() => _ChainCheckState();
}

class _ChainCheckState extends State<_ChainCheck> {
  Future<Map<String, dynamic>>? _check;

  void _run() {
    setState(() {
      _check = widget.services.session.call('GET', widget.path);
    });
  }

  @override
  Widget build(BuildContext context) => Section(
    title: widget.title,
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          'Recomputes every entry\'s hash to show the history has not been altered.',
          style: Theme.of(context).textTheme.bodySmall,
        ),
        const SizedBox(height: Space.sm),
        if (_check != null)
          FutureBuilder<Map<String, dynamic>>(
            future: _check,
            builder: (context, snapshot) {
              if (snapshot.hasError) {
                return LoadFailure(snapshot.error!, services: widget.services, retry: _run);
              }
              final data = snapshot.data;
              if (data == null) return const LinearProgressIndicator(minHeight: 2);
              final ok = data['ok'] == true;
              return Padding(
                padding: const EdgeInsets.only(bottom: Space.sm),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    StatusBadge(
                      ok ? 'Chain intact' : 'Problem found',
                      tone: ok ? Tone.good : Tone.bad,
                    ),
                    const SizedBox(height: Space.xs),
                    Text('Entries checked: ${data['rows_checked']}'),
                    if (!ok) Text('First bad entry: ${data['first_bad_position']}'),
                    if (data['problem'] != null) Text('${data['problem']}'),
                  ],
                ),
              );
            },
          ),
        Align(
          alignment: Alignment.centerLeft,
          child: OutlinedButton(onPressed: _run, child: const Text('Check chain integrity')),
        ),
      ],
    ),
  );
}

class AuditPage extends StatefulWidget {
  const AuditPage({required this.services, super.key});

  final AppServices services;

  @override
  State<AuditPage> createState() => _AuditPageState();
}

class _AuditPageState extends State<AuditPage> {
  int _generation = 0;

  void _verified() => setState(() => _generation += 1);

  @override
  Widget build(BuildContext context) {
    final spec = screenById('audit');
    final services = widget.services;
    return WorkspacePage(
      title: spec.title,
      subtitle: spec.note,
      children: [
        Section(
          title: 'Verification',
          child: RecordLoader(
            key: ValueKey('session-$_generation'),
            path: screenById('account').objects.single.path,
            services: services,
            rows: 1,
            builder: (context, session, _) {
              final until = DateTime.tryParse('${session['step_up_valid_until']}');
              final valid = until != null && until.isAfter(DateTime.now());
              return Wrap(
                spacing: Space.md,
                runSpacing: Space.sm,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  StatusBadge(
                    valid ? 'Verified until ${formatDate(until)}' : 'Not verified',
                    tone: valid ? Tone.good : Tone.warn,
                  ),
                  if (!valid)
                    const Text('Reading the log needs your password and authenticator code.'),
                  OutlinedButton(
                    onPressed: () async {
                      if (await services.session.verify()) _verified();
                    },
                    child: Text(valid ? 'Verify again' : 'Verify'),
                  ),
                ],
              );
            },
          ),
        ),
        _ChainCheck(title: 'Chain integrity', path: spec.objects.single.path, services: services),
        ListCard(
          key: ValueKey('entries-$_generation'),
          spec: spec.lists.single,
          services: services,
          params: const {},
        ),
      ],
    );
  }
}

// ---- Configuration ------------------------------------------------------------------------------
const Map<String, String> _flagNames = {
  'FEATURE_FLAG_POOLED_RESALE_CAPACITY': 'Pooled resale capacity',
  'FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER': 'External payment provider',
};
const Map<String, String> _flagEffects = {
  'FEATURE_FLAG_POOLED_RESALE_CAPACITY':
      'Lets capacity count across a seller\'s purchases. Production needs a legal approval '
      'reference.',
  'FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER':
      'Reserved for a future provider. Version 1 uses manual external payment only.',
};
const Map<String, String> _configNames = {
  'resale_capacity.model': 'Capacity model',
  'platform.maintenance': 'Maintenance mode',
};
const String _maintenanceKey = 'platform.maintenance';
const String _maintenanceEffect =
    'Customer app only: new orders, listings, products and sign-ups are refused; running orders can finish.';

class ConfigPage extends StatelessWidget {
  const ConfigPage({required this.services, super.key});

  final AppServices services;

  Widget _row(BuildContext context, String title, String detail, List<Widget> trailing) => Padding(
    padding: const EdgeInsets.symmetric(vertical: Space.sm),
    child: Wrap(
      alignment: WrapAlignment.spaceBetween,
      crossAxisAlignment: WrapCrossAlignment.center,
      spacing: Space.md,
      runSpacing: Space.sm,
      children: [
        ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 520),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, style: Theme.of(context).textTheme.titleSmall),
              Text(detail, style: Theme.of(context).textTheme.bodySmall),
            ],
          ),
        ),
        Wrap(spacing: Space.sm, crossAxisAlignment: WrapCrossAlignment.center, children: trailing),
      ],
    ),
  );

  /// D-119 item 5: maintenance has its own form (on/off, the message users see, a reason).
  Widget _maintenanceRow(
    BuildContext context,
    Map<String, dynamic> item,
    ActionSpec spec,
    VoidCallback reload,
  ) {
    final value = item['value'] is Map
        ? (item['value'] as Map).cast<String, dynamic>()
        : const <String, dynamic>{};
    final on = value['active'] == true;
    final message = '${value['message'] ?? ''}';
    return _row(
      context,
      _configNames[_maintenanceKey]!,
      [
        _maintenanceEffect,
        if (on && message.isNotEmpty) 'Message: "$message"',
        if (item['version'] != null) 'Version ${item['version']}',
      ].join(' '),
      [
        StatusBadge(on ? 'On' : 'Off', tone: on ? Tone.warn : Tone.neutral),
        OutlinedButton(
          onPressed: () async {
            final done = await openAction(
              context,
              spec: spec,
              services: services,
              title: on ? 'Switch maintenance off' : 'Switch maintenance on',
              // Switching on asks for the message users will see; switching off clears it.
              prefill: on ? {'active': false, 'message': ''} : {'active': true},
              summary: [
                ('Current value', on ? 'On' : 'Off'),
                ('Proposed value', on ? 'Off' : 'On'),
                ('Effect', _maintenanceEffect),
              ],
            );
            if (done) reload();
          },
          child: Text(on ? 'Turn off' : 'Turn on'),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final spec = screenById('config');
    ActionSpec action(String ending) => spec.actions.firstWhere((a) => a.path.endsWith(ending));
    return RecordPage(
      title: spec.title,
      services: services,
      subtitle: 'Each change creates a new version, with your reason, after verification.',
      path: spec.objects.first.path,
      body: (config, reload) {
        final fixed = (config['fixed_policies'] as List<dynamic>).cast<String>();
        final editable = (config['editable_policies'] as List<dynamic>).cast<String>();
        return [
          WorkspaceTabs(
            labels: const [
              'Feature flags',
              'Remote configuration',
              'Policies',
              'Maintenance history',
            ],
            pages: [
              (context) => Section(
                title: 'Feature flags',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (final flag in rowsOf(config['feature_flags']))
                      _row(
                        context,
                        _flagNames[flag['key']] ?? '${flag['key']}',
                        [
                          _flagEffects[flag['key']] ?? '',
                          if (flag['version'] != null) 'Version ${flag['version']}',
                        ].join(' '),
                        [
                          StatusBadge(
                            flag['value'] == true ? 'On' : 'Off',
                            tone: flag['value'] == true ? Tone.good : Tone.neutral,
                          ),
                          OutlinedButton(
                            onPressed: () async {
                              final on = flag['value'] == true;
                              final done = await openAction(
                                context,
                                spec: action('/feature-flags'),
                                services: services,
                                title: 'Change ${_flagNames[flag['key']] ?? flag['key']}',
                                prefill: {'key': flag['key'], 'value': !on},
                                summary: [
                                  ('Current value', on ? 'On' : 'Off'),
                                  ('Proposed value', on ? 'Off' : 'On'),
                                  ('Effect', _flagEffects[flag['key']] ?? ''),
                                ],
                              );
                              if (done) reload();
                            },
                            child: Text(flag['value'] == true ? 'Turn off' : 'Turn on'),
                          ),
                        ],
                      ),
                  ],
                ),
              ),
              (context) => Section(
                title: 'Remote configuration',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (final item in rowsOf(config['remote_config']))
                      if (item['key'] == _maintenanceKey)
                        _maintenanceRow(context, item, action('/maintenance'), reload)
                      else
                        _row(
                          context,
                          _configNames[item['key']] ?? '${item['key']}',
                          [
                            'Current: ${displayField('model', item['value'])}',
                            humanize('${item['config_class']}'),
                            if (item['version'] != null) 'Version ${item['version']}',
                          ].join(' · '),
                          [
                            OutlinedButton(
                              onPressed: () async {
                                final done = await openAction(
                                  context,
                                  spec: action('/config'),
                                  services: services,
                                  title: 'Change ${_configNames[item['key']] ?? item['key']}',
                                  prefill: {'key': item['key']},
                                  summary: [
                                    ('Current value', displayField('model', item['value'])),
                                  ],
                                );
                                if (done) reload();
                              },
                              child: const Text('Change'),
                            ),
                          ],
                        ),
                  ],
                ),
              ),
              (context) => Section(
                title: 'Policies',
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (final policy in rowsOf(config['policies']))
                      _row(
                        context,
                        '${policy['policy_key']}',
                        'Version ${policy['version']}, effective '
                            '${displayValue(policy['effective_from'])}',
                        [
                          if (fixed.contains(policy['policy_key']))
                            const StatusBadge('Fixed', tone: Tone.neutral)
                          else if (editable.any((e) => e.startsWith('${policy['policy_key']}')))
                            const StatusBadge('Change in Rewards', tone: Tone.info)
                          else
                            const StatusBadge('Read only', tone: Tone.neutral),
                        ],
                      ),
                  ],
                ),
              ),
              (context) => _MaintenanceHistory(path: spec.objects.last.path, services: services),
            ],
          ),
        ];
      },
    );
  }
}

// ---- Rewards ------------------------------------------------------------------------------------
String _percent(int bps) => '${bps ~/ 100}.${(bps % 100).toString().padLeft(2, '0')}%';

class RewardsPage extends StatelessWidget {
  const RewardsPage({required this.services, super.key});

  final AppServices services;

  @override
  Widget build(BuildContext context) {
    final spec = screenById('rewards');
    return RecordPage(
      title: spec.title,
      services: services,
      path: spec.objects.single.path,
      actions: (_, reload) => [
        ActionBar(
          actions: [
            for (final action in spec.actions)
              if (placeholders(action.path).isEmpty) action,
          ],
          services: services,
          onDone: reload,
        ),
      ],
      body: (policy, reload) {
        final versions = rowsOf(policy['versions']);
        final current = versions.where((v) => v['version'] == policy['current_version']);
        final params = current.isEmpty
            ? const <String, dynamic>{}
            : current.first['params'] as Map<String, dynamic>;
        final rate = params['purchase_rate_bps'] as int?;
        final fixed = params['purchase_fixed_paise'] as int?;
        return [
          ResponsiveGrid(
            children: [
              SummaryCard(
                label: 'Purchase reward rate',
                value: rate == null ? '-' : _percent(rate),
                icon: Icons.percent,
              ),
              SummaryCard(
                label: 'Fixed part',
                value: fixed == null ? '-' : formatPaise(fixed),
                icon: Icons.add_card_outlined,
              ),
              SummaryCard(
                label: 'Current version',
                value: '${policy['current_version'] ?? '-'}',
                icon: Icons.tag,
              ),
            ],
          ),
          const SizedBox(height: Space.md),
          Section(
            title: 'Fixed by owner decision',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                ValueView(Map<String, dynamic>.from(policy['fixed_policies'] as Map)),
                const SizedBox(height: Space.sm),
                Text('${policy['note']}', style: Theme.of(context).textTheme.bodySmall),
              ],
            ),
          ),
          WorkspaceTabs(
            labels: const ['Versions', 'Overrides', 'Reward ledger', 'Commissions'],
            pages: [
              (_) => Panel(
                padded: false,
                child: RecordTable(
                  columns: const ['version', 'effective_from', 'approved_by', 'reason'],
                  rows: versions,
                  onOpen: (row) => showRecord(
                    context,
                    title: 'Version ${row['version']}',
                    row: row,
                    services: services,
                  ),
                ),
              ),
              for (final list in spec.lists)
                (_) => ListCard(
                  spec: list,
                  services: services,
                  params: const {},
                  rowActions: spec.actions,
                  onChanged: reload,
                ),
            ],
          ),
        ];
      },
    );
  }
}

// ---- Message Box --------------------------------------------------------------------------------
class MessagesPage extends StatefulWidget {
  const MessagesPage({required this.services, super.key});

  final AppServices services;

  @override
  State<MessagesPage> createState() => _MessagesPageState();
}

class _MessagesPageState extends State<MessagesPage> {
  int _generation = 0;

  ScreenSpec get _spec => screenById('messages');

  /// The server's required values, then the note every template may carry.
  List<FieldSpec> _templateFields(Map<String, dynamic> template) {
    final required = (template['required'] as List<dynamic>).cast<String>();
    return [
      for (final name in required)
        FieldSpec(
          'params.$name',
          name == 'amount_paise' ? 'Amount (₹)' : labelOf(name),
          required: true,
          kind: switch (name) {
            'amount_paise' => FieldKind.money,
            'note' => FieldKind.multiline,
            _ => FieldKind.text,
          },
        ),
      if (!required.contains('note'))
        const FieldSpec('params.note', 'Your message (optional)', kind: FieldKind.multiline),
    ];
  }

  /// Template values are typed one field at a time, never as raw data.
  Future<void> _sendAlert(List<Map<String, dynamic>> templates) async {
    final template = await showDialog<Map<String, dynamic>>(
      context: context,
      builder: (dialog) => SimpleDialog(
        title: const Text('Choose a template'),
        children: [
          for (final item in templates)
            SimpleDialogOption(
              onPressed: () => Navigator.pop(dialog, item),
              child: Text('${item['title']}'),
            ),
        ],
      ),
    );
    if (template == null || !mounted) return;
    final base = _spec.actions.firstWhere((a) => a.path.endsWith('/alerts'));
    final done = await openAction(
      context,
      spec: ActionSpec(
        base.label,
        base.path,
        fields: [...base.fields, ..._templateFields(template)],
      ),
      services: widget.services,
      prefill: {'template_code': template['code']},
      summary: [('Template', '${template['title']}'), ('Text', '${template['body']}')],
    );
    if (done && mounted) setState(() => _generation += 1);
  }

  Future<void> _revise(
    BuildContext sheet,
    Map<String, dynamic> alert,
    List<Map<String, dynamic>> templates,
  ) async {
    final template = templates.where((t) => t['code'] == alert['template_code']);
    final base = _spec.actions.firstWhere((a) => a.method == 'PATCH');
    final done = await openAction(
      sheet,
      spec: ActionSpec(
        base.label,
        base.path,
        method: base.method,
        fields: [...base.fields, if (template.isNotEmpty) ..._templateFields(template.first)],
      ),
      services: widget.services,
      params: {'alert_id': '${alert['alert_id']}'},
    );
    if (done && sheet.mounted) Navigator.of(sheet).pop();
    if (done && mounted) setState(() => _generation += 1);
  }

  @override
  Widget build(BuildContext context) {
    final spec = _spec;
    final services = widget.services;
    return RecordPage(
      title: spec.title,
      subtitle: spec.note,
      services: services,
      path: spec.objects.single.path,
      actions: (data, reload) => [
        OutlinedButton(
          onPressed: () => _sendAlert(rowsOf(data['alerts'])),
          child: const Text('Send a targeted alert'),
        ),
        OutlinedButton(
          onPressed: () async {
            final done = await openAction(
              context,
              spec: spec.actions.firstWhere((a) => a.path.endsWith('/broadcasts')),
              services: services,
            );
            if (done && mounted) setState(() => _generation += 1);
          },
          child: const Text('Send a broadcast'),
        ),
      ],
      body: (data, _) => [
        WorkspaceTabs(
          key: ValueKey(_generation),
          labels: const ['Alerts', 'Broadcasts', 'Templates'],
          pages: [
            (context) => ListCard(
              spec: spec.lists[0],
              services: services,
              params: const {},
              onOpen: (row) => showPanel<void>(
                context,
                (sheet) => SingleChildScrollView(
                  padding: const EdgeInsets.all(Space.lg),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text('${row['title']}', style: Theme.of(sheet).textTheme.titleLarge),
                      const SizedBox(height: Space.md),
                      ValueView(row),
                      const SizedBox(height: Space.md),
                      OutlinedButton(
                        onPressed: () => _revise(sheet, row, rowsOf(data['alerts'])),
                        child: const Text('Revise this alert'),
                      ),
                    ],
                  ),
                ),
              ),
            ),
            (context) => ListCard(spec: spec.lists[1], services: services, params: const {}),
            (context) => Panel(
              padded: false,
              child: RecordTable(
                columns: const ['title', 'code', 'body', 'required'],
                rows: rowsOf(data['alerts']),
              ),
            ),
          ],
        ),
      ],
    );
  }
}
