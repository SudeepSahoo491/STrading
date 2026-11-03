/// The generic workspace: server records, paged lists and action forms, from the catalogue. All
/// user content is plain text; there is no WebView and no rich rendering. Writes never queue
/// offline, and nothing here shows success unless the server accepted the request.
library;

import 'dart:convert';
import 'dart:math';
import 'dart:typed_data' show Uint8List;

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;

import '../core/api_client.dart';
import '../core/session.dart';
import '../design/theme.dart';
import '../design/widgets.dart';
import 'catalog.dart';
import 'flow_steps.dart';
import 'record_pages.dart';
import 'user_pages.dart';

class AppServices {
  const AppServices(this.session, {http.Client? fileClient}) : _fileClient = fileClient;

  final SessionManager session;
  final http.Client? _fileClient;

  /// A screenshot's short-lived signed URL, read into memory only (never written to disk).
  Future<Uint8List> fetchEvidence(String evidenceId) =>
      _fetchFile('/v1/admin/payment-evidence/${Uri.encodeComponent(evidenceId)}/file');

  /// A ticket or report attachment, the same way (D-121).
  Future<Uint8List> fetchAttachment(String attachmentId) =>
      _fetchFile('/v1/admin/attachments/${Uri.encodeComponent(attachmentId)}/file');

  Future<Uint8List> _fetchFile(String path) async {
    final data = await session.call('GET', path);
    final client = _fileClient ?? http.Client();
    final response = await client.get(Uri.parse(data['url'] as String));
    if (response.statusCode != 200) {
      throw const ApiFailure(502, 'EVIDENCE_UNAVAILABLE', 'The file could not be opened.');
    }
    return response.bodyBytes;
  }
}

String fillPath(String path, Map<String, String> params) => path.replaceAllMapped(
  RegExp(r'\{(\w+)\}'),
  (match) => Uri.encodeComponent(params[match.group(1)] ?? ''),
);

/// A random version 4 UUID, as the API expects: one per form, so a retry cannot act twice.
String newIdempotencyKey() {
  final random = Random.secure();
  final bytes = List<int>.generate(16, (_) => random.nextInt(256));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  final hex = bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
  return '${hex.substring(0, 8)}-${hex.substring(8, 12)}-${hex.substring(12, 16)}-'
      '${hex.substring(16, 20)}-${hex.substring(20)}';
}

/// Keeps a key while the request is unchanged, so a retry cannot act twice, and takes a new one
/// when the administrator changes the form, so a corrected request is a new request.
class FormKey {
  String? _body;
  String _key = newIdempotencyKey();

  String keyFor(Object body) {
    final encoded = jsonEncode(body);
    if (_body != null && _body != encoded) _key = newIdempotencyKey();
    _body = encoded;
    return _key;
  }

  void reset() {
    _body = null;
    _key = newIdempotencyKey();
  }
}

/// The page for a record. Records with their own workflow have their own page.
Widget pageFor(String id, AppServices services, Map<String, String> params) => switch (id) {
  'user' => UserPage(userId: params['user_id']!, services: services),
  'order' => OrderPage(orderId: params['order_id']!, services: services),
  'case' => CasePage(caseId: params['case_id']!, services: services),
  'ticket' => TicketPage(ticketId: params['ticket_id']!, services: services),
  'report' => ReportPage(reportId: params['report_id']!, services: services),
  'risk' => RiskCasePage(caseId: params['case_id']!, services: services),
  _ => ScreenPage(spec: screenById(id), services: services, params: params),
};

void openRecord(BuildContext context, String id, AppServices services, Map<String, String> params) {
  Navigator.of(
    context,
  ).push(MaterialPageRoute<void>(builder: (_) => pageFor(id, services, params)));
}

/// What a failed read means, with the next useful step. Step-up is a choice on the page: the
/// server still refuses until it has been completed.
class LoadFailure extends StatelessWidget {
  const LoadFailure(this.error, {required this.services, required this.retry, super.key});

  final Object error;
  final AppServices services;
  final VoidCallback retry;

  @override
  Widget build(BuildContext context) {
    final failure = error;
    if (failure is ApiFailure && failure.code == 'STAFF_STEP_UP_REQUIRED') {
      return VerifyPanel(services: services, onVerified: retry);
    }
    if (failure is ApiFailure && failure.status == 403) {
      return const EmptyState('You are not allowed to see this.', icon: Icons.block);
    }
    return ErrorState(friendly(error), onRetry: retry);
  }
}

class VerifyPanel extends StatelessWidget {
  const VerifyPanel({required this.services, required this.onVerified, super.key});

  final AppServices services;
  final VoidCallback onVerified;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.all(Space.lg),
    child: Column(
      children: [
        const Icon(Icons.verified_user_outlined, size: 28, color: Palette.cyprus),
        const SizedBox(height: Space.sm),
        const Text(
          'This information needs fresh verification. Enter your action password and a new '
          'authenticator code. Verification lasts a few minutes.',
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: Space.md),
        FilledButton(
          onPressed: () async {
            if (await services.session.verify()) onVerified();
          },
          child: const Text('Verify'),
        ),
      ],
    ),
  );
}

/// Loads one server record and rebuilds on [reload].
class RecordLoader extends StatefulWidget {
  const RecordLoader({
    required this.path,
    required this.services,
    required this.builder,
    this.rows = 6,
    super.key,
  });

  final String path;
  final AppServices services;
  final Widget Function(BuildContext context, Map<String, dynamic> data, VoidCallback reload)
  builder;
  final int rows;

  @override
  State<RecordLoader> createState() => _RecordLoaderState();
}

class _RecordLoaderState extends State<RecordLoader> {
  late Future<Map<String, dynamic>> _load = _fetch();

  Future<Map<String, dynamic>> _fetch() => widget.services.session.call('GET', widget.path);

  void _reload() {
    setState(() {
      _load = _fetch();
    });
  }

  @override
  Widget build(BuildContext context) => FutureBuilder<Map<String, dynamic>>(
    future: _load,
    builder: (context, snapshot) {
      if (snapshot.hasError) {
        return Panel(
          padded: false,
          child: LoadFailure(snapshot.error!, services: widget.services, retry: _reload),
        );
      }
      final data = snapshot.data;
      if (data == null || snapshot.connectionState != ConnectionState.done) {
        return Panel(padded: false, child: Skeleton(rows: widget.rows));
      }
      return widget.builder(context, data, _reload);
    },
  );
}

/// Opens an action's form and reports the server's answer. Returns true when it was accepted.
Future<bool> openAction(
  BuildContext context, {
  required ActionSpec spec,
  required AppServices services,
  Map<String, String> params = const {},
  Map<String, Object?> prefill = const {},
  List<(String, String)> summary = const [],
  String? title,
}) async {
  final done = await showPanel<bool>(
    context,
    (_) => ActionSheet(
      spec: spec,
      services: services,
      params: params,
      prefill: prefill,
      summary: summary,
      title: title,
    ),
  );
  if (done != true) return false;
  if (context.mounted) showResult(context, '${title ?? spec.label}: done.');
  return true;
}

/// Header buttons for a record's eligible actions; a menu when there are several.
class ActionBar extends StatelessWidget {
  const ActionBar({
    required this.actions,
    required this.services,
    required this.onDone,
    this.params = const {},
    this.extra = const [],
    super.key,
  });

  final List<ActionSpec> actions;
  final AppServices services;
  final Map<String, String> params;
  final VoidCallback onDone;

  /// Actions with their own form. Each reports whether the server accepted it.
  final List<(String, Future<bool> Function(BuildContext context))> extra;

  Future<void> _run(BuildContext context, ActionSpec action) async {
    if (await openAction(context, spec: action, services: services, params: params)) onDone();
  }

  Future<void> _runExtra(
    BuildContext context,
    Future<bool> Function(BuildContext context) run,
  ) async {
    if (await run(context)) onDone();
  }

  @override
  Widget build(BuildContext context) {
    final items = <(String, VoidCallback)>[
      for (final action in actions) (action.label, () => _run(context, action)),
      for (final (label, run) in extra) (label, () => _runExtra(context, run)),
    ];
    if (items.isEmpty) return const SizedBox.shrink();
    if (items.length <= 2) {
      return Wrap(
        spacing: Space.sm,
        runSpacing: Space.sm,
        children: [
          for (final (label, run) in items) OutlinedButton(onPressed: run, child: Text(label)),
        ],
      );
    }
    return PopupMenuButton<VoidCallback>(
      tooltip: 'Actions',
      onSelected: (run) => run(),
      itemBuilder: (_) => [
        for (final (label, run) in items) PopupMenuItem(value: run, child: Text(label)),
      ],
      child: const Padding(
        padding: EdgeInsets.symmetric(horizontal: Space.md, vertical: Space.sm),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              'Actions',
              style: TextStyle(color: Palette.cyprus, fontWeight: FontWeight.w600),
            ),
            Icon(Icons.arrow_drop_down, color: Palette.cyprus),
          ],
        ),
      ),
    );
  }
}

class ScreenPage extends StatefulWidget {
  const ScreenPage({
    required this.spec,
    required this.services,
    this.params = const {},
    this.filters = const {},
    super.key,
  });

  final ScreenSpec spec;
  final AppServices services;
  final Map<String, String> params;

  /// Filters a link opened this page with, for example from a Dashboard card.
  final Map<String, String> filters;

  @override
  State<ScreenPage> createState() => _ScreenPageState();
}

class _ScreenPageState extends State<ScreenPage> {
  int _generation = 0;
  Map<String, dynamic> _record = const {};

  void _reload() => setState(() => _generation += 1);

  List<ActionSpec> get _headerActions => [
    for (final action in widget.spec.actions)
      if (placeholders(action.path).every(widget.params.containsKey) && action.appliesTo(_record))
        action,
  ];

  Widget _list(ListSpec list) => ListCard(
    key: ValueKey('${list.path}-$_generation'),
    spec: list,
    services: widget.services,
    params: widget.params,
    filters: widget.filters,
    rowActions: widget.spec.actions,
    onChanged: _reload,
  );

  @override
  Widget build(BuildContext context) {
    final spec = widget.spec;
    final lists = spec.lists;
    final objects = spec.objects.where(
      (object) => placeholders(object.path).every(widget.params.containsKey),
    );
    final actions = _headerActions;
    final subtitle = [if (widget.params.isNotEmpty) widget.params.values.first, ?spec.note];
    return WorkspacePage(
      title: spec.title,
      subtitle: subtitle.isEmpty ? null : subtitle.join(' · '),
      actions: [
        IconButton(onPressed: _reload, icon: const Icon(Icons.refresh), tooltip: 'Refresh'),
        if (actions.isNotEmpty)
          ActionBar(
            actions: actions,
            services: widget.services,
            params: widget.params,
            onDone: _reload,
          ),
      ],
      children: [
        for (final object in objects)
          Padding(
            padding: const EdgeInsets.only(bottom: Space.md),
            child: RecordLoader(
              key: ValueKey('${object.path}-$_generation'),
              path: fillPath(object.path, widget.params),
              services: widget.services,
              builder: (context, data, _) {
                if (!identical(_record, data) && widget.params.isNotEmpty) {
                  WidgetsBinding.instance.addPostFrameCallback((_) {
                    if (mounted) setState(() => _record = data);
                  });
                }
                return Panel(title: object.title, child: ValueView(data));
              },
            ),
          ),
        if (lists.length == 1)
          _list(lists.single)
        else if (lists.isNotEmpty)
          WorkspaceTabs(
            key: ValueKey(_generation),
            labels: [for (final list in lists) list.title],
            pages: [for (final list in lists) (_) => _list(list)],
          ),
      ],
    );
  }
}

/// The actions a chosen row can take, filled in from the row. Only IDs are copied: a row's own
/// `reason` is history, not the reason for this new decision.
List<ActionSpec> rowActionsFor(
  List<ActionSpec> actions,
  Map<String, dynamic> row,
  Map<String, String> params,
) {
  bool known(String name) => row[name] != null || params.containsKey(name);
  return [
    for (final action in actions)
      if (action.appliesTo(row))
        if (placeholders(action.path).isNotEmpty
            ? placeholders(action.path).every(known) &&
                  placeholders(action.path).any((name) => row[name] != null)
            : action.fields.any(
                (f) =>
                    f.required &&
                    f.name.endsWith('_id') &&
                    f.name != 'user_id' &&
                    row[f.name] != null,
              ))
          action,
  ];
}

Map<String, String> rowParams(ActionSpec action, Map<String, dynamic> row) => {
  for (final name in placeholders(action.path))
    if (row[name] != null) name: '${row[name]}',
};

Map<String, Object?> rowPrefill(ActionSpec action, Map<String, dynamic> row) => {
  for (final field in action.fields)
    if (field.name.endsWith('_id') && row[field.name] != null) field.name: row[field.name],
};

class ListCard extends StatefulWidget {
  const ListCard({
    required this.spec,
    required this.services,
    required this.params,
    this.filters = const {},
    this.rowActions = const [],
    this.onChanged,
    this.onOpen,
    super.key,
  });

  final ListSpec spec;
  final AppServices services;
  final Map<String, String> params;
  final Map<String, String> filters;
  final List<ActionSpec> rowActions;
  final VoidCallback? onChanged;

  /// Replaces the default way of opening a row.
  final ValueChanged<Map<String, dynamic>>? onOpen;

  @override
  State<ListCard> createState() => _ListCardState();
}

class _ListCardState extends State<ListCard> {
  final List<Map<String, dynamic>> _rows = [];
  final Map<String, TextEditingController> _text = {};
  final Map<String, String?> _chosen = {};
  bool _hidden = false;
  String? _cursor;
  Object? _error;
  bool _busy = false;
  bool _loaded = false;

  bool get _missingRequired => widget.spec.filters.any(
    (filter) => filter.required && (_text[filter.name]?.text.trim().isEmpty ?? true),
  );

  @override
  void initState() {
    super.initState();
    for (final filter in widget.spec.filters) {
      final initial = widget.filters[filter.name];
      if (filter.kind == FieldKind.text) {
        _text[filter.name] = TextEditingController(text: initial);
      } else if (filter.kind == FieldKind.select) {
        _chosen[filter.name] = initial;
      }
    }
    if (!_missingRequired) _load();
  }

  @override
  void dispose() {
    for (final input in _text.values) {
      input.dispose();
    }
    super.dispose();
  }

  String _path(String? cursor) {
    final path = fillPath(widget.spec.path, widget.params);
    // A link's filter with no field of its own on this list still applies.
    final known = {for (final filter in widget.spec.filters) filter.name};
    final fixed = {
      for (final entry in widget.filters.entries)
        if (!known.contains(entry.key)) entry.key: entry.value,
    };
    final query = <String, String>{
      for (final entry in _text.entries)
        if (entry.value.text.trim().isNotEmpty) entry.key: entry.value.text.trim(),
      ...fixed,
      for (final entry in _chosen.entries)
        if (entry.value != null) entry.key: entry.value!,
      if (_hidden) 'include_hidden': 'true',
      'cursor': ?cursor,
    };
    if (query.isEmpty) return path;
    final separator = path.contains('?') ? '&' : '?';
    return '$path$separator${Uri(queryParameters: query).query}';
  }

  Future<void> _load({bool more = false}) async {
    if (_missingRequired) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final page = await widget.services.session.call('GET', _path(more ? _cursor : null));
      final items = (page['items'] as List<dynamic>? ?? const []).cast<Map<String, dynamic>>();
      if (!mounted) return;
      setState(() {
        if (!more) _rows.clear();
        _rows.addAll(items);
        _cursor = page['next_cursor'] as String?;
        _loaded = true;
      });
    } on Object catch (error) {
      if (mounted) setState(() => _error = error);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _open(Map<String, dynamic> row) async {
    final override = widget.onOpen;
    if (override != null) {
      override(row);
      return;
    }
    final spec = widget.spec;
    final services = widget.services;
    final evidence = spec.evidenceKey;
    if (evidence != null) {
      await Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => EvidencePage(evidenceId: '${row[evidence]}', services: services),
        ),
      );
      return;
    }
    final target = spec.openScreen;
    final fallback = spec.orOpen;
    if (target != null && row[spec.openKey] != null) {
      await Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => pageFor(target, services, {spec.openParam!: '${row[spec.openKey]}'}),
        ),
      );
      return;
    }
    if (fallback != null && row[fallback.$3] != null) {
      await Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => pageFor(fallback.$1, services, {fallback.$2: '${row[fallback.$3]}'}),
        ),
      );
      return;
    }
    await showRecord(
      context,
      title: spec.title,
      row: row,
      actions: rowActionsFor(widget.rowActions, row, widget.params),
      services: services,
      params: widget.params,
      onChanged: () {
        _load();
        widget.onChanged?.call();
      },
    );
  }

  Widget _filter(FieldSpec filter) => SizedBox(
    width: 240,
    child: switch (filter.kind) {
      FieldKind.select => DropdownButtonFormField<String>(
        isExpanded: true,
        value: _chosen[filter.name],
        decoration: InputDecoration(labelText: filter.label),
        items: [
          const DropdownMenuItem(child: Text('Any')),
          for (final option in filter.options)
            DropdownMenuItem(value: option, child: Text(humanize(option))),
        ],
        onChanged: (value) {
          _chosen[filter.name] = value;
          _load();
        },
      ),
      FieldKind.checkbox => CheckboxListTile(
        dense: true,
        contentPadding: EdgeInsets.zero,
        title: Text(filter.label),
        value: _hidden,
        onChanged: (value) {
          _hidden = value ?? false;
          _load();
        },
      ),
      _ => TextField(
        controller: _text[filter.name],
        textInputAction: TextInputAction.search,
        decoration: InputDecoration(
          labelText: filter.label,
          prefixIcon: const Icon(Icons.search, size: 18),
        ),
        onSubmitted: (_) => _load(),
      ),
    },
  );

  @override
  Widget build(BuildContext context) {
    final spec = widget.spec;
    return Panel(
      padded: false,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (spec.filters.isNotEmpty)
            Padding(
              padding: const EdgeInsets.all(Space.md),
              child: Wrap(
                spacing: Space.sm,
                runSpacing: Space.sm,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  for (final filter in spec.filters) _filter(filter),
                  if (_text.isNotEmpty)
                    OutlinedButton(onPressed: _load, child: const Text('Search')),
                ],
              ),
            ),
          if (_busy) const LinearProgressIndicator(minHeight: 2),
          if (_error != null)
            LoadFailure(_error!, services: widget.services, retry: _load)
          else if (_missingRequired && !_loaded)
            EmptyState('Enter ${spec.filters.first.label.toLowerCase()} to see this list.')
          else if (_busy && !_loaded)
            const Skeleton()
          else if (_loaded && _rows.isEmpty)
            EmptyState(spec.emptyMessage ?? 'Nothing here.')
          else
            RecordTable(columns: spec.columns, rows: _rows, onOpen: _open),
          if (_cursor != null && !_busy)
            Padding(
              padding: const EdgeInsets.all(Space.sm),
              child: Center(
                child: TextButton(
                  onPressed: () => _load(more: true),
                  child: const Text('Load more'),
                ),
              ),
            ),
        ],
      ),
    );
  }
}

/// One record with the actions it can take.
Future<void> showRecord(
  BuildContext context, {
  required String title,
  required Map<String, dynamic> row,
  required AppServices services,
  List<ActionSpec> actions = const [],
  Map<String, String> params = const {},
  VoidCallback? onChanged,
}) => showPanel<void>(
  context,
  (sheet) => SingleChildScrollView(
    padding: const EdgeInsets.all(Space.lg),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        Text(title, style: Theme.of(sheet).textTheme.titleLarge),
        const SizedBox(height: Space.md),
        ValueView(row),
        for (final action in actions)
          Padding(
            padding: const EdgeInsets.only(top: Space.sm),
            child: OutlinedButton(
              onPressed: () async {
                final done = await openAction(
                  sheet,
                  spec: action,
                  services: services,
                  params: {...params, ...rowParams(action, row)},
                  prefill: rowPrefill(action, row),
                );
                if (done) {
                  if (sheet.mounted) Navigator.of(sheet).pop();
                  onChanged?.call();
                }
              },
              child: Text(action.label),
            ),
          ),
      ],
    ),
  ),
);

/// A payment screenshot, in memory only. The whole app is under FLAG_SECURE.
class EvidencePage extends StatefulWidget {
  const EvidencePage({
    required this.evidenceId,
    required this.services,
    this.attachment = false,
    super.key,
  });

  final String evidenceId;
  final AppServices services;

  /// A ticket or report attachment instead of a payment screenshot.
  final bool attachment;

  @override
  State<EvidencePage> createState() => _EvidencePageState();
}

class _EvidencePageState extends State<EvidencePage> {
  late Future<Uint8List> _bytes = _fetch();

  Future<Uint8List> _fetch() => widget.attachment
      ? widget.services.fetchAttachment(widget.evidenceId)
      : widget.services.fetchEvidence(widget.evidenceId);

  void _retry() {
    setState(() {
      _bytes = _fetch();
    });
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: Text('${widget.attachment ? 'File' : 'Evidence'} ${widget.evidenceId}')),
    body: FutureBuilder<Uint8List>(
      future: _bytes,
      builder: (context, snapshot) {
        if (snapshot.hasError) {
          return Center(
            child: LoadFailure(snapshot.error!, services: widget.services, retry: _retry),
          );
        }
        final bytes = snapshot.data;
        if (bytes == null) return const Center(child: CircularProgressIndicator());
        return InteractiveViewer(
          child: Center(
            child: Image.memory(
              bytes,
              errorBuilder: (_, _, _) => const EmptyState(
                'This file is not a picture, so it cannot be shown here.',
                icon: Icons.insert_drive_file_outlined,
              ),
            ),
          ),
        );
      },
    ),
  );
}

const Map<String, String> _reversalLabels = {
  'LICENCE': 'Revoke the buyer\'s licence and Owned Thing',
  'PURCHASE_REWARD': 'Purchase reward',
  'REFERRAL_COMMISSION': 'Referral commission',
  'BUYER_CAPACITY': 'Buyer selling capacity',
  'SELLER_CAPACITY': 'Seller selling capacity',
  'SELLER_SALE_REWARD': 'Seller\'s ₹5 sale reward',
  'SELLER_SETTLEMENT': 'Seller settlement',
};
const Set<String> _wholeReversals = {'LICENCE', 'REFERRAL_COMMISSION', 'SELLER_SALE_REWARD'};
const Set<String> _signedReversals = {'BUYER_CAPACITY', 'SELLER_CAPACITY'};

class ActionSheet extends StatefulWidget {
  const ActionSheet({
    required this.spec,
    required this.services,
    required this.params,
    this.prefill = const {},
    this.summary = const [],
    this.title,
    super.key,
  });

  final ActionSpec spec;
  final AppServices services;
  final Map<String, String> params;

  /// Fields already decided by the screen. They are sent as they are, never typed again.
  final Map<String, Object?> prefill;

  /// What the administrator should see before submitting: target, current state, effect.
  final List<(String, String)> summary;
  final String? title;

  @override
  State<ActionSheet> createState() => _ActionSheetState();
}

class _ActionSheetState extends State<ActionSheet> {
  final Map<String, TextEditingController> _inputs = {};
  final Map<String, Object?> _values = {};
  final Set<String> _reversals = {};
  late final List<String> _pathFields = placeholders(
    widget.spec.path,
  ).where((name) => !widget.params.containsKey(name)).toList();

  final _key = FormKey();
  String? _error;
  bool _busy = false;
  Map<String, dynamic>? _result;

  TextEditingController _input(String name) => _inputs.putIfAbsent(name, TextEditingController.new);

  @override
  void dispose() {
    for (final input in _inputs.values) {
      input.dispose();
    }
    super.dispose();
  }

  void _fail(String message) => setState(() => _error = message);

  List<Map<String, Object?>>? _reversalBody() {
    final items = <Map<String, Object?>>[];
    for (final kind in _reversals) {
      if (_wholeReversals.contains(kind)) {
        items.add({'kind': kind});
        continue;
      }
      final amount = parseRupees(
        _input('reversal.$kind').text,
        signed: _signedReversals.contains(kind),
      );
      if (amount == null || amount == 0) {
        _fail('Enter an amount for ${_reversalLabels[kind]!.toLowerCase()}.');
        return null;
      }
      items.add({'kind': kind, 'amount_paise': amount});
    }
    return items;
  }

  Map<String, Object?>? _body() {
    final body = <String, Object?>{...widget.prefill};
    final nested = <String, Object?>{};
    for (final field in widget.spec.fields) {
      if (widget.prefill.containsKey(field.name)) continue;
      if (field.kind == FieldKind.reversals) {
        final items = _reversalBody();
        if (items == null) return null;
        body[field.name] = items;
        continue;
      }
      final Object? value = switch (field.kind) {
        FieldKind.checkbox => _values[field.name] ?? false,
        FieldKind.select => _values[field.name],
        _ => _input(field.name).text.trim(),
      };
      if (value == null || value == '') {
        if (field.required) {
          _fail('Enter ${field.label.toLowerCase()}.');
          return null;
        }
        continue;
      }
      final Object? parsed;
      switch (field.kind) {
        case FieldKind.number:
          parsed = int.tryParse(value as String);
          if (parsed == null) {
            _fail('${field.label} must be a whole number.');
            return null;
          }
        case FieldKind.money || FieldKind.signedMoney:
          parsed = parseRupees(value as String, signed: field.kind == FieldKind.signedMoney);
          if (parsed == null) {
            _fail('${field.label} must be an amount like 1250.50.');
            return null;
          }
        case FieldKind.dateTime:
          final date = DateTime.tryParse(value as String);
          if (date == null) {
            _fail('Use a date like 2027-01-31 18:30.');
            return null;
          }
          parsed = date.toUtc().toIso8601String();
        default:
          parsed = value;
      }
      if (field.name.startsWith('params.')) {
        nested[field.name.substring('params.'.length)] = parsed;
      } else {
        body[field.name] = parsed;
      }
    }
    if (nested.isNotEmpty) body['params'] = nested;
    return body;
  }

  Future<void> _submit() async {
    final path = {
      ...widget.params,
      for (final name in _pathFields) name: _input('path.$name').text.trim(),
    };
    if (path.values.any((value) => value.isEmpty)) {
      _fail('Fill in every ID.');
      return;
    }
    final body = _body();
    if (body == null) return;
    final confirm = widget.spec.confirm;
    if (confirm != null) {
      final yes = await confirmAction(
        context,
        title: widget.title ?? widget.spec.label,
        message: confirm,
      );
      if (!yes) return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    final session = widget.services.session;
    try {
      final data = await session.call(
        widget.spec.method,
        fillPath(widget.spec.path, path),
        body: body,
        headers: {'Idempotency-Key': _key.keyFor(body)},
      );
      if (widget.spec.endsSession) {
        await session.clear();
        session.onEnded?.call();
        return;
      }
      if (widget.spec.showResult) {
        if (mounted) setState(() => _result = data);
        return;
      }
      if (mounted) Navigator.of(context).pop(true);
    } on SessionEnded {
      return;
    } on Object catch (error) {
      if (mounted) setState(() => _error = friendly(error));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _pickDate(TextEditingController input) async {
    final now = DateTime.now();
    final date = await showDatePicker(
      context: context,
      firstDate: now,
      lastDate: now.add(const Duration(days: 3650)),
    );
    if (date == null || !mounted) return;
    final time = await showTimePicker(context: context, initialTime: TimeOfDay.now());
    if (time == null) return;
    final picked = DateTime(date.year, date.month, date.day, time.hour, time.minute);
    input.text = picked.toIso8601String().substring(0, 16).replaceFirst('T', ' ');
  }

  Widget _reversalField() => StatefulBuilder(
    builder: (context, update) => Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          'Choose what this case reverses. Leave everything unticked to reverse nothing.',
          style: Theme.of(context).textTheme.bodySmall,
        ),
        for (final entry in _reversalLabels.entries) ...[
          CheckboxListTile(
            dense: true,
            contentPadding: EdgeInsets.zero,
            controlAffinity: ListTileControlAffinity.leading,
            title: Text(entry.value),
            subtitle: _wholeReversals.contains(entry.key) ? const Text('Reversed in full') : null,
            value: _reversals.contains(entry.key),
            onChanged: (on) => update(() {
              if (on ?? false) {
                _reversals.add(entry.key);
              } else {
                _reversals.remove(entry.key);
              }
            }),
          ),
          if (_reversals.contains(entry.key) && !_wholeReversals.contains(entry.key))
            Padding(
              padding: const EdgeInsets.only(bottom: Space.sm),
              child: TextField(
                controller: _input('reversal.${entry.key}'),
                keyboardType: const TextInputType.numberWithOptions(decimal: true, signed: true),
                decoration: InputDecoration(
                  labelText: _signedReversals.contains(entry.key)
                      ? 'Change (₹, + or -)'
                      : 'Amount (₹)',
                ),
              ),
            ),
        ],
      ],
    ),
  );

  Widget _field(FieldSpec field) {
    final money = field.kind == FieldKind.money || field.kind == FieldKind.signedMoney;
    return switch (field.kind) {
      FieldKind.reversals => _reversalField(),
      FieldKind.select => DropdownButtonFormField<String>(
        isExpanded: true,
        decoration: InputDecoration(labelText: field.label),
        items: [
          for (final option in field.options)
            DropdownMenuItem(value: option, child: Text(humanize(option))),
        ],
        onChanged: (value) => _values[field.name] = value,
      ),
      FieldKind.checkbox => StatefulBuilder(
        builder: (context, update) => CheckboxListTile(
          contentPadding: EdgeInsets.zero,
          controlAffinity: ListTileControlAffinity.leading,
          title: Text(field.label),
          value: _values[field.name] as bool? ?? false,
          onChanged: (value) => update(() => _values[field.name] = value ?? false),
        ),
      ),
      _ => TextField(
        controller: _input(field.name),
        obscureText: field.kind == FieldKind.secret,
        enableSuggestions: field.kind != FieldKind.secret,
        autocorrect: field.kind != FieldKind.secret,
        minLines: field.kind == FieldKind.multiline ? 2 : 1,
        maxLines: field.kind == FieldKind.multiline ? 4 : 1,
        keyboardType: money
            ? TextInputType.numberWithOptions(
                decimal: true,
                signed: field.kind == FieldKind.signedMoney,
              )
            : field.kind == FieldKind.number
            ? TextInputType.number
            : null,
        decoration: InputDecoration(
          labelText: field.label,
          suffixIcon: field.kind == FieldKind.dateTime
              ? IconButton(
                  tooltip: 'Pick a date and time',
                  icon: const Icon(Icons.event_outlined),
                  onPressed: () => _pickDate(_input(field.name)),
                )
              : null,
        ),
      ),
    };
  }

  @override
  Widget build(BuildContext context) {
    final result = _result;
    return Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(Space.lg),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(widget.title ?? widget.spec.label, style: Theme.of(context).textTheme.titleLarge),
            const SizedBox(height: Space.md),
            if (result != null) ...[
              ValueView(result),
              const SizedBox(height: Space.md),
              FilledButton(
                onPressed: () => Navigator.of(context).pop(true),
                child: const Text('Done'),
              ),
            ] else ...[
              for (final (label, value) in widget.summary)
                Padding(
                  padding: const EdgeInsets.only(bottom: Space.sm),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(label, style: Theme.of(context).textTheme.labelMedium),
                      Text(value),
                    ],
                  ),
                ),
              for (final name in _pathFields)
                Padding(
                  padding: const EdgeInsets.only(bottom: Space.md),
                  child: TextField(
                    controller: _input('path.$name'),
                    decoration: InputDecoration(labelText: labelOf(name)),
                  ),
                ),
              for (final field in widget.spec.fields)
                if (!widget.prefill.containsKey(field.name))
                  Padding(
                    padding: const EdgeInsets.only(bottom: Space.md),
                    child: _field(field),
                  ),
              Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  TextButton(
                    onPressed: _busy ? null : () => Navigator.of(context).pop(false),
                    child: const Text('Cancel'),
                  ),
                  const SizedBox(width: Space.sm),
                  FilledButton(onPressed: _busy ? null : _submit, child: const Text('Submit')),
                ],
              ),
            ],
            if (_busy) const LinearProgressIndicator(minHeight: 2),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: Space.sm),
                child: Text(_error!, style: const TextStyle(color: Palette.danger)),
              ),
          ],
        ),
      ),
    );
  }
}
