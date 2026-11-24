/// The shared building blocks of every workspace. Values come from the server; these widgets only
/// format them. Nested records render as labelled sections, never as raw JSON.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'theme.dart';

// ---- copy (owner, D-153) ------------------------------------------------------------------------
/// A STrading public ID (`USR-…`, `ORD-…`, `CASE-…`, `TKT-…`, …).
final RegExp _publicId = RegExp(r'^[A-Z]{2,5}-[0-9A-Z]{8,20}$');

/// Whether a value is a public ID the Super Admin can copy.
bool isCopyableId(Object? value) => value is String && _publicId.hasMatch(value.trim());

/// Copies [value] to the clipboard and confirms it.
Future<void> copyValue(BuildContext context, String value) async {
  final messenger = ScaffoldMessenger.maybeOf(context);
  await Clipboard.setData(ClipboardData(text: value.trim()));
  messenger?.showSnackBar(
    SnackBar(content: Text('Copied ${value.trim()}'), duration: const Duration(seconds: 2)),
  );
}

/// A small copy button shown next to every public ID.
class CopyButton extends StatelessWidget {
  const CopyButton(this.value, {super.key});

  final String value;

  @override
  Widget build(BuildContext context) => IconButton(
    icon: const Icon(Icons.copy_rounded, size: 18),
    tooltip: 'Copy ${value.trim()}',
    visualDensity: VisualDensity.compact,
    onPressed: () => copyValue(context, value),
  );
}

// ---- formatting ---------------------------------------------------------------------------------
String labelOf(String key) {
  const special = {
    'id': 'ID',
    'utr': 'UTR',
    'ocr': 'OCR',
    'bps': 'bps',
    'url': 'URL',
    'kyc': 'KYC',
  };
  final words = key.split('_').where((w) => w.isNotEmpty).map((w) => special[w] ?? w).toList();
  if (words.isEmpty) return key;
  final first = words.first;
  words[0] = first == first.toUpperCase() ? first : first[0].toUpperCase() + first.substring(1);
  return words.join(' ');
}

/// Words for a server code such as `AWAITING_SELLER_EVIDENCE`. Only for fields that hold codes:
/// user text and identifiers are shown exactly as stored.
String humanize(String value) {
  if (!RegExp(r'^[A-Z][A-Z0-9_]*$').hasMatch(value)) return value;
  final text = value.replaceAll('_', ' ').toLowerCase();
  return text[0].toUpperCase() + text.substring(1);
}

const Set<String> _codeKeys = {
  'status',
  'kind',
  'role',
  'category',
  'severity',
  'priority',
  'decision',
  'result',
  'source',
  'audience',
  'channel',
  'operation',
  'model',
};

bool isCodeKey(String key) =>
    _codeKeys.contains(key) ||
    key.endsWith('_status') ||
    key.endsWith('_type') ||
    key.endsWith('_code') ||
    key.endsWith('_class');

const List<String> _months = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
];

/// IST, as the consumer app shows dates: `4 Oct 2026, 12:59 pm`.
String formatDate(DateTime value) {
  final ist = value.toUtc().add(const Duration(hours: 5, minutes: 30));
  final hour = ist.hour % 12 == 0 ? 12 : ist.hour % 12;
  final minute = ist.minute.toString().padLeft(2, '0');
  final suffix = ist.hour < 12 ? 'am' : 'pm';
  return '${ist.day} ${_months[ist.month - 1]} ${ist.year}, $hour:$minute $suffix';
}

final RegExp _isoDate = RegExp(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}');

/// One value as readable text. Money has its server-formatted `display`.
String displayValue(Object? value) {
  if (value == null) return '-';
  if (value is bool) return value ? 'Yes' : 'No';
  if (value is String) {
    if (_isoDate.hasMatch(value)) {
      final parsed = DateTime.tryParse(value);
      if (parsed != null) return formatDate(parsed);
    }
    return value;
  }
  if (value is Map) {
    final display = value['display'];
    if (display != null) return '$display';
    return value.entries.map((e) => '${labelOf('${e.key}')}: ${displayValue(e.value)}').join(' · ');
  }
  if (value is Iterable) return value.map(displayValue).join(', ');
  return '$value';
}

/// A named value: server codes read as words.
String displayField(String key, Object? value) {
  if (value is String && isCodeKey(key)) return humanize(value);
  if (value is Iterable && key.endsWith('reasons')) {
    return value.map((item) => humanize('$item')).join(', ');
  }
  return displayValue(value);
}

/// Whole paise from typed rupees, with no floating point. Null when it is not a valid amount.
int? parseRupees(String text, {bool signed = false}) {
  final clean = text.replaceAll(',', '').replaceAll('₹', '').trim();
  final match = RegExp(r'^([+-]?)(\d{1,13})(?:\.(\d{1,2}))?$').firstMatch(clean);
  if (match == null) return null;
  final negative = match.group(1) == '-';
  if (negative && !signed) return null;
  final paise =
      int.parse(match.group(2)!) * 100 + int.parse((match.group(3) ?? '').padRight(2, '0'));
  return negative ? -paise : paise;
}

/// Rupees as the server writes them (`₹2,129`, `₹48.40`, `₹1,00,000`), for a figure it has not
/// produced yet.
String formatPaise(int paise) {
  final whole = (paise.abs() ~/ 100).toString();
  final fraction = (paise.abs() % 100).toString().padLeft(2, '0');
  var grouped = whole;
  if (whole.length > 3) {
    final head = whole.substring(0, whole.length - 3);
    final tail = whole.substring(whole.length - 3);
    final parts = <String>[];
    for (var end = head.length; end > 0; end -= 2) {
      parts.insert(0, head.substring(end < 2 ? 0 : end - 2, end));
    }
    grouped = '${parts.join(',')},$tail';
  }
  final cents = fraction == '00' ? '' : '.$fraction';
  return '${paise < 0 ? '-' : ''}₹$grouped$cents';
}

bool isMoney(Object? value) => value is Map && value.containsKey('display');

// ---- status --------------------------------------------------------------------------------------
enum Tone { good, warn, bad, info, neutral }

Tone toneOf(String status) {
  final s = status.toUpperCase();
  const good = [
    'ACTIVE',
    'COMPLETED',
    'APPROVED',
    'VERIFIED',
    'RESOLVED',
    'CLEAN',
    'CLOSED',
    'PUBLISHED',
    'SOLD',
    'READY',
    'OK',
  ];
  const bad = [
    'REJECTED',
    'BLOCKED',
    'FAILED',
    'SUSPENDED',
    'REVOKED',
    'CANCELLED',
    'EXPIRED',
    'HIGH',
    'URGENT',
    'CRITICAL',
    'FROZEN',
    'REFUSED',
    'DELETED',
  ];
  const warn = [
    'PENDING',
    'OPEN',
    'AWAITING',
    'UNDER_REVIEW',
    'VERIFYING',
    'HOLD',
    'LOCKED',
    'IN_PROGRESS',
    'ACTION_REQUIRED',
    'MEDIUM',
  ];
  if (bad.any(s.contains)) return Tone.bad;
  if (warn.any(s.contains)) return Tone.warn;
  if (good.any(s.contains)) return Tone.good;
  return Tone.neutral;
}

class StatusBadge extends StatelessWidget {
  const StatusBadge(this.status, {this.tone, super.key});

  final String status;
  final Tone? tone;

  @override
  Widget build(BuildContext context) {
    final (background, foreground) = switch (tone ?? toneOf(status)) {
      Tone.good => (Palette.successTint, Palette.success),
      Tone.warn => (Palette.warningTint, Palette.warning),
      Tone.bad => (Palette.dangerTint, Palette.danger),
      Tone.info => (Palette.infoTint, Palette.info),
      Tone.neutral => (Palette.neutralTint, Palette.muted),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: background,
        borderRadius: const BorderRadius.all(Radius.circular(6)),
      ),
      child: Text(
        humanize(status),
        style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: foreground),
      ),
    );
  }
}

const Set<String> statusKeys = {
  'status',
  'access_status',
  'moderation_status',
  'severity',
  'priority',
  'result',
  'decision',
};

// ---- structure -------------------------------------------------------------------------------------
class PageHeader extends StatelessWidget {
  const PageHeader(this.title, {this.subtitle, this.actions = const [], super.key});

  final String title;
  final String? subtitle;
  final List<Widget> actions;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: Space.lg),
    child: Wrap(
      spacing: Space.md,
      runSpacing: Space.sm,
      alignment: WrapAlignment.spaceBetween,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 640),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(title, style: Theme.of(context).textTheme.headlineSmall),
              if (subtitle != null) ...[
                const SizedBox(height: Space.xs),
                Text(subtitle!, style: Theme.of(context).textTheme.bodySmall),
              ],
            ],
          ),
        ),
        if (actions.isNotEmpty) Wrap(spacing: Space.sm, runSpacing: Space.sm, children: actions),
      ],
    ),
  );
}

class Panel extends StatelessWidget {
  const Panel({required this.child, this.title, this.trailing, this.padded = true, super.key});

  final String? title;
  final Widget? trailing;
  final Widget child;
  final bool padded;

  @override
  Widget build(BuildContext context) => Card(
    // Each control inside stays its own accessible item.
    semanticContainer: false,
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (title != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(Space.lg, Space.md, Space.lg, Space.sm),
            child: Row(
              children: [
                Expanded(child: Text(title!, style: Theme.of(context).textTheme.titleMedium)),
                ?trailing,
              ],
            ),
          ),
        if (padded) Padding(padding: const EdgeInsets.all(Space.lg), child: child) else child,
      ],
    ),
  );
}

class SummaryCard extends StatelessWidget {
  const SummaryCard({
    required this.label,
    required this.value,
    required this.icon,
    this.tone = Tone.neutral,
    this.onTap,
    super.key,
  });

  final String label;
  final String value;
  final IconData icon;
  final Tone tone;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final color = switch (tone) {
      Tone.good => Palette.success,
      Tone.warn => Palette.warning,
      Tone.bad => Palette.danger,
      Tone.info => Palette.info,
      Tone.neutral => Palette.cyprus,
    };
    return Card(
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.all(Space.md),
          child: Row(
            children: [
              Icon(icon, size: 20, color: color),
              const SizedBox(width: Space.md),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      value,
                      style: const TextStyle(
                        fontSize: 20,
                        fontWeight: FontWeight.w700,
                        color: Palette.ink,
                        fontFeatures: [FontFeature.tabularFigures()],
                      ),
                    ),
                    Text(label, style: Theme.of(context).textTheme.bodySmall),
                  ],
                ),
              ),
              if (onTap != null) const Icon(Icons.chevron_right, size: 18, color: Palette.muted),
            ],
          ),
        ),
      ),
    );
  }
}

/// Equal cells per row, up to four, wrapping on narrow screens.
class ResponsiveGrid extends StatelessWidget {
  const ResponsiveGrid({required this.children, this.minCell = 220, super.key});

  final List<Widget> children;
  final double minCell;

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, constraints) {
      final columns = (constraints.maxWidth / minCell).floor().clamp(1, 4);
      final width = (constraints.maxWidth - Space.md * (columns - 1)) / columns;
      return Wrap(
        spacing: Space.md,
        runSpacing: Space.md,
        children: [for (final child in children) SizedBox(width: width, child: child)],
      );
    },
  );
}

/// Labelled values. Nested records become sections and lists of records become rows; JSON is
/// never shown.
class ValueView extends StatelessWidget {
  const ValueView(this.data, {this.hide = const {}, super.key});

  final Map<String, dynamic> data;
  final Set<String> hide;

  @override
  Widget build(BuildContext context) {
    final simple = <MapEntry<String, dynamic>>[];
    final nested = <MapEntry<String, dynamic>>[];
    for (final entry in data.entries) {
      if (hide.contains(entry.key) || entry.key == 'csrf_token') continue;
      final value = entry.value;
      final complex =
          (value is Map && !isMoney(value)) ||
          (value is List && value.isNotEmpty && value.first is Map);
      (complex ? nested : simple).add(entry);
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (simple.isNotEmpty)
          ResponsiveGrid(
            minCell: 200,
            children: [for (final entry in simple) _Field(entry.key, entry.value)],
          ),
        for (final entry in nested) ...[
          const SizedBox(height: Space.lg),
          Text(labelOf(entry.key), style: Theme.of(context).textTheme.titleSmall),
          const SizedBox(height: Space.sm),
          if (entry.value is Map)
            ValueView(Map<String, dynamic>.from(entry.value as Map))
          else
            for (final row in entry.value as List)
              Padding(
                padding: const EdgeInsets.only(bottom: Space.sm),
                child: DecoratedBox(
                  decoration: const BoxDecoration(
                    border: Border(left: BorderSide(color: Palette.line, width: 3)),
                  ),
                  child: Padding(
                    padding: const EdgeInsets.only(left: Space.md),
                    child: ValueView(Map<String, dynamic>.from(row as Map)),
                  ),
                ),
              ),
        ],
      ],
    );
  }
}

class _Field extends StatelessWidget {
  const _Field(this.name, this.value);

  final String name;
  final Object? value;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Text(labelOf(name), style: Theme.of(context).textTheme.labelMedium),
      const SizedBox(height: 2),
      if (statusKeys.contains(name) && value is String)
        StatusBadge(value! as String)
      else if (isCopyableId(value))
        Row(
          children: [
            Flexible(child: SelectableText(displayField(name, value))),
            CopyButton(value! as String),
          ],
        )
      else
        SelectableText(displayField(name, value)),
    ],
  );
}

/// One page of a workspace: back, title, actions, content. Keeps wide pages readable.
class WorkspacePage extends StatelessWidget {
  const WorkspacePage({
    required this.title,
    required this.children,
    this.subtitle,
    this.actions = const [],
    super.key,
  });

  final String title;
  final String? subtitle;
  final List<Widget> actions;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => Scaffold(
    backgroundColor: Palette.sand,
    body: LayoutBuilder(
      builder: (context, constraints) => ListView(
        padding: EdgeInsets.all(constraints.maxWidth < 700 ? Space.md : Space.xl),
        children: [
          Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 1280),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (Navigator.canPop(context))
                    Align(
                      alignment: Alignment.centerLeft,
                      child: TextButton.icon(
                        onPressed: () => Navigator.maybePop(context),
                        icon: const Icon(Icons.arrow_back, size: 18),
                        label: const Text('Back'),
                      ),
                    ),
                  PageHeader(title, subtitle: subtitle, actions: actions),
                  ...children,
                ],
              ),
            ),
          ),
        ],
      ),
    ),
  );
}

/// Tabs that build a page the first time it opens and keep it (filters, cursor) afterwards.
class WorkspaceTabs extends StatefulWidget {
  const WorkspaceTabs({required this.labels, required this.pages, super.key});

  final List<String> labels;
  final List<WidgetBuilder> pages;

  @override
  State<WorkspaceTabs> createState() => _WorkspaceTabsState();
}

class _WorkspaceTabsState extends State<WorkspaceTabs> with SingleTickerProviderStateMixin {
  late final TabController _tabs = TabController(length: widget.labels.length, vsync: this)
    ..addListener(_changed);
  final Set<int> _opened = {0};

  void _changed() => setState(() => _opened.add(_tabs.index));

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      TabBar(
        controller: _tabs,
        isScrollable: true,
        tabs: [for (final label in widget.labels) Tab(text: label, height: 40)],
      ),
      const SizedBox(height: Space.md),
      for (var index = 0; index < widget.pages.length; index += 1)
        if (_opened.contains(index))
          Offstage(
            offstage: index != _tabs.index,
            child: Builder(builder: widget.pages[index]),
          ),
    ],
  );
}

/// A table on wide screens and record cards on phones. The first column is the row's title.
/// Headers sort the rows already loaded; the server has no sort parameter.
class RecordTable extends StatefulWidget {
  const RecordTable({required this.columns, required this.rows, this.onOpen, super.key});

  final List<String> columns;
  final List<Map<String, dynamic>> rows;
  final ValueChanged<Map<String, dynamic>>? onOpen;

  @override
  State<RecordTable> createState() => _RecordTableState();
}

class _RecordTableState extends State<RecordTable> {
  int? _sort;
  bool _ascending = true;

  static int _compare(Object? first, Object? second) {
    Object? plain(Object? value) => value is Map ? value['amount_paise'] : value;
    final a = plain(first);
    final b = plain(second);
    if (a is num && b is num) return a.compareTo(b);
    return '${a ?? ''}'.toLowerCase().compareTo('${b ?? ''}'.toLowerCase());
  }

  List<Map<String, dynamic>> get _rows {
    final sort = _sort;
    if (sort == null) return widget.rows;
    final column = widget.columns[sort];
    final rows = [...widget.rows]..sort((a, b) => _compare(a[column], b[column]));
    return _ascending ? rows : rows.reversed.toList();
  }

  /// D-122: a row the server marks as needing attention (a locked order that did not succeed)
  /// is shown in red.
  static bool _alert(Map<String, dynamic> row) => row['needs_attention'] == true;

  Widget _cell(String column, Object? value) {
    if (statusKeys.contains(column) && value is String) return StatusBadge(value);
    final text = ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 240),
      child: Text(displayField(column, value), maxLines: 2, overflow: TextOverflow.ellipsis),
    );
    if (!isCopyableId(value)) return text;
    return Row(mainAxisSize: MainAxisSize.min, children: [text, CopyButton(value! as String)]);
  }

  Widget _table(double width) {
    final onOpen = widget.onOpen;
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      child: ConstrainedBox(
        constraints: BoxConstraints(minWidth: width),
        child: DataTable(
          showCheckboxColumn: false,
          headingRowHeight: 40,
          dataRowMinHeight: 44,
          dataRowMaxHeight: 60,
          horizontalMargin: Space.lg,
          columnSpacing: Space.xl,
          sortColumnIndex: _sort,
          sortAscending: _ascending,
          headingTextStyle: Theme.of(context).textTheme.labelMedium,
          columns: [
            for (final column in widget.columns)
              DataColumn(
                label: Text(labelOf(column)),
                onSort: (index, ascending) => setState(() {
                  _sort = index;
                  _ascending = ascending;
                }),
              ),
          ],
          rows: [
            for (final row in _rows)
              DataRow(
                color: _alert(row) ? const WidgetStatePropertyAll(Palette.dangerTint) : null,
                onSelectChanged: onOpen == null ? null : (_) => onOpen(row),
                cells: [for (final column in widget.columns) DataCell(_cell(column, row[column]))],
              ),
          ],
        ),
      ),
    );
  }

  Widget _card(Map<String, dynamic> row) {
    final columns = widget.columns;
    final first = columns.first;
    final badge = columns.skip(1).where((c) => statusKeys.contains(c) && row[c] is String);
    final rest = columns.skip(1).where((c) => !badge.contains(c) && row[c] != null);
    final onOpen = widget.onOpen;
    final alert = _alert(row);
    return InkWell(
      onTap: onOpen == null ? null : () => onOpen(row),
      child: DecoratedBox(
        decoration: alert
            ? const BoxDecoration(
                color: Palette.dangerTint,
                border: Border(left: BorderSide(color: Palette.danger, width: 4)),
              )
            : const BoxDecoration(),
        child: Padding(
          padding: const EdgeInsets.all(Space.md),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (alert)
                const Padding(
                  padding: EdgeInsets.only(bottom: 4),
                  child: Text(
                    'Not successful',
                    style: TextStyle(color: Palette.danger, fontWeight: FontWeight.w700),
                  ),
                ),
              Row(
                children: [
                  Expanded(
                    child: Text(
                      displayField(first, row[first]),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: Theme.of(context).textTheme.titleSmall,
                    ),
                  ),
                  if (isCopyableId(row[first])) CopyButton(row[first] as String),
                  for (final column in badge.take(1)) StatusBadge(row[column] as String),
                ],
              ),
              for (final column in rest)
                if (isCopyableId(row[column]))
                  Row(
                    children: [
                      Flexible(
                        child: Text(
                          '${labelOf(column)}: ${displayField(column, row[column])}',
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: Theme.of(context).textTheme.bodySmall,
                        ),
                      ),
                      CopyButton(row[column] as String),
                    ],
                  )
                else
                  Padding(
                    padding: const EdgeInsets.only(top: 3),
                    child: Text(
                      '${labelOf(column)}: ${displayField(column, row[column])}',
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, constraints) {
      if (constraints.maxWidth >= 720) return _table(constraints.maxWidth);
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final (index, row) in _rows.indexed) ...[
            if (index > 0) const Divider(height: 1),
            _card(row),
          ],
        ],
      );
    },
  );
}

/// A form or record: a dialog on wide screens and a sheet on phones.
Future<T?> showPanel<T>(BuildContext context, WidgetBuilder builder) {
  if (MediaQuery.sizeOf(context).width >= 700) {
    return showDialog<T>(
      context: context,
      builder: (dialog) => Dialog(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 560, maxHeight: 680),
          child: builder(dialog),
        ),
      ),
    );
  }
  return showModalBottomSheet<T>(
    context: context,
    isScrollControlled: true,
    useRootNavigator: true,
    useSafeArea: true,
    builder: builder,
  );
}

// ---- states -------------------------------------------------------------------------------------
class EmptyState extends StatelessWidget {
  const EmptyState(this.message, {this.icon = Icons.inbox_outlined, super.key});

  final String message;
  final IconData icon;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: Space.xl, horizontal: Space.lg),
    child: Column(
      children: [
        Icon(icon, size: 28, color: Palette.muted),
        const SizedBox(height: Space.sm),
        Text(message, textAlign: TextAlign.center, style: Theme.of(context).textTheme.bodyMedium),
      ],
    ),
  );
}

class ErrorState extends StatelessWidget {
  const ErrorState(this.message, {required this.onRetry, super.key});

  final String message;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.all(Space.lg),
    child: Column(
      children: [
        const Icon(Icons.error_outline, size: 28, color: Palette.danger),
        const SizedBox(height: Space.sm),
        Text(message, textAlign: TextAlign.center),
        const SizedBox(height: Space.sm),
        OutlinedButton(onPressed: onRetry, child: const Text('Try again')),
      ],
    ),
  );
}

/// A calm placeholder while the server answers.
class Skeleton extends StatelessWidget {
  const Skeleton({this.rows = 4, super.key});

  final int rows;

  @override
  Widget build(BuildContext context) => Semantics(
    label: 'Loading',
    child: Padding(
      padding: const EdgeInsets.all(Space.lg),
      child: Column(
        children: [
          for (var i = 0; i < rows; i += 1)
            Container(
              height: 14,
              margin: const EdgeInsets.only(bottom: Space.md),
              decoration: const BoxDecoration(
                color: Palette.neutralTint,
                borderRadius: BorderRadius.all(Radius.circular(4)),
              ),
            ),
        ],
      ),
    ),
  );
}

/// Asks the administrator to confirm, naming the record and the effect.
Future<bool> confirmAction(
  BuildContext context, {
  required String title,
  required String message,
  String confirm = 'Confirm',
  bool destructive = false,
}) async {
  final yes = await showDialog<bool>(
    context: context,
    builder: (dialog) => AlertDialog(
      title: Text(title),
      content: Text(message),
      actions: [
        TextButton(onPressed: () => Navigator.pop(dialog, false), child: const Text('Back')),
        FilledButton(
          style: destructive ? FilledButton.styleFrom(backgroundColor: Palette.danger) : null,
          onPressed: () => Navigator.pop(dialog, true),
          child: Text(confirm),
        ),
      ],
    ),
  );
  return yes ?? false;
}

void showResult(BuildContext context, String message) {
  ScaffoldMessenger.maybeOf(context)
    ?..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(message)));
}
