/// Order, payment case and ticket records. Each keeps what the server has established apart from
/// what a party submitted: evidence is never proof, and automatic matching is not bank
/// confirmation.
library;

import 'package:flutter/material.dart';

import '../core/session.dart';
import '../design/theme.dart';
import '../design/widgets.dart';
import 'catalog.dart';
import 'control_pages.dart';
import 'flow_steps.dart';
import 'generic_pages.dart';

Map<String, dynamic> pick(Map<String, dynamic> data, List<String> keys) => {
  for (final key in keys)
    if (data.containsKey(key)) key: data[key],
};

List<String> rowsOfIds(Object? value) => [
  for (final id in value as List<dynamic>? ?? const []) '$id',
];

List<Map<String, dynamic>> rowsOf(Object? value) =>
    (value as List<dynamic>? ?? const []).cast<Map<String, dynamic>>();

/// A record page: the title stays on screen while the server answers.
class RecordPage extends StatefulWidget {
  const RecordPage({
    required this.path,
    required this.title,
    required this.services,
    required this.body,
    this.subtitle,
    this.actions,
    super.key,
  });

  final String path;
  final String title;
  final String? subtitle;
  final AppServices services;
  final List<Widget> Function(Map<String, dynamic> data, VoidCallback reload) body;
  final List<Widget> Function(Map<String, dynamic> data, VoidCallback reload)? actions;

  @override
  State<RecordPage> createState() => _RecordPageState();
}

class _RecordPageState extends State<RecordPage> {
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
      final data = snapshot.connectionState == ConnectionState.done ? snapshot.data : null;
      final actions = widget.actions;
      return WorkspacePage(
        title: widget.title,
        subtitle: widget.subtitle,
        actions: [
          IconButton(onPressed: _reload, icon: const Icon(Icons.refresh), tooltip: 'Refresh'),
          if (data != null && actions != null) ...actions(data, _reload),
        ],
        children: [
          if (snapshot.hasError)
            Panel(
              padded: false,
              child: LoadFailure(snapshot.error!, services: widget.services, retry: _reload),
            )
          else if (data == null)
            const Panel(padded: false, child: Skeleton(rows: 8))
          else
            ...widget.body(data, _reload),
        ],
      );
    },
  );
}

class Section extends StatelessWidget {
  const Section({required this.title, required this.child, this.tag, super.key});

  final String title;
  final String? tag;
  final Widget child;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: Space.md),
    child: Panel(
      title: title,
      trailing: tag == null ? null : StatusBadge(tag!, tone: Tone.info),
      child: child,
    ),
  );
}

/// A record's ID that opens that record.
class RecordLink extends StatelessWidget {
  const RecordLink({required this.label, required this.id, required this.onTap, super.key});

  final String label;
  final String id;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => InkWell(
    onTap: onTap,
    child: Padding(
      padding: const EdgeInsets.symmetric(vertical: Space.xs),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label, style: Theme.of(context).textTheme.labelMedium),
          Text(
            id,
            style: const TextStyle(color: Palette.cyprus, fontWeight: FontWeight.w600),
          ),
        ],
      ),
    ),
  );
}

/// One order as everyone needs to see it: from the order page and from a payment case.
class OrderSections extends StatelessWidget {
  const OrderSections({required this.order, required this.services, super.key});

  final Map<String, dynamic> order;
  final AppServices services;

  Widget _evidence(BuildContext context, Map<String, dynamic> item) {
    final ocr = item['ocr'] as Map<String, dynamic>?;
    final integrity = item['integrity'] as Map<String, dynamic>?;
    return Padding(
      padding: const EdgeInsets.only(bottom: Space.lg),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          ValueView(
            pick(item, const [
              'role',
              'status',
              'utr_reference',
              'amount_claimed',
              'payment_route',
              'version_no',
              'file_status',
              'created_at',
            ]),
          ),
          if (ocr != null) ...[
            const SizedBox(height: Space.sm),
            Text('Read from the screenshot', style: Theme.of(context).textTheme.titleSmall),
            ValueView(ocr),
          ],
          if (integrity != null) ...[
            const SizedBox(height: Space.sm),
            Text('Screenshot integrity', style: Theme.of(context).textTheme.titleSmall),
            ValueView(integrity),
          ],
          const SizedBox(height: Space.sm),
          Align(
            alignment: Alignment.centerLeft,
            child: OutlinedButton.icon(
              onPressed: () => Navigator.of(context).push(
                MaterialPageRoute<void>(
                  builder: (_) =>
                      EvidencePage(evidenceId: '${item['evidence_id']}', services: services),
                ),
              ),
              icon: const Icon(Icons.image_outlined, size: 18),
              label: const Text('View screenshot'),
            ),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final payment = order['payment'] as Map<String, dynamic>?;
    final settlement = order['settlement'] as Map<String, dynamic>?;
    final evidence = rowsOf(order['evidence']);
    final checks = rowsOf(order['verifications']);
    final cases = rowsOf(order['review_cases']);
    final history = rowsOf(order['history']);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Section(
          title: 'Order',
          child: ValueView(
            pick(order, const [
              'status',
              'amount',
              'listing_type',
              'buyer_evidence_status',
              'seller_evidence_status',
              'frozen_from_status',
              'purchase_reward',
              'lock_expires_at',
              'created_at',
              'completed_at',
            ]),
          ),
        ),
        // D-122 item 4: the listing item the buyer saw.
        if (order['item'] is Map)
          Section(
            title: 'Listing the buyer saw',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                // D-123: the product itself, from a short-lived preview link.
                if ((order['item'] as Map)['preview_url'] is String)
                  Padding(
                    padding: const EdgeInsets.only(bottom: Space.sm),
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(12),
                      child: Image.network(
                        (order['item'] as Map)['preview_url'] as String,
                        height: 220,
                        fit: BoxFit.contain,
                        errorBuilder: (_, _, _) => const Text('The preview could not be loaded.'),
                      ),
                    ),
                  ),
                ValueView(
                  Map<String, dynamic>.from(order['item'] as Map),
                  hide: const {'preview_url'},
                ),
              ],
            ),
          ),
        if (order['payment_instruction'] is Map)
          Section(
            title: 'What the buyer was told to pay',
            child: ValueView(Map<String, dynamic>.from(order['payment_instruction'] as Map)),
          ),
        Section(
          title: 'People and product',
          child: Wrap(
            spacing: Space.xl,
            runSpacing: Space.sm,
            children: [
              RecordLink(
                label: 'Buyer',
                id: '${order['buyer_id']}',
                onTap: () =>
                    openRecord(context, 'user', services, {'user_id': '${order['buyer_id']}'}),
              ),
              RecordLink(
                label: 'Seller',
                id: '${order['seller_id']}',
                onTap: () =>
                    openRecord(context, 'user', services, {'user_id': '${order['seller_id']}'}),
              ),
              if (order['product_id'] != null)
                RecordLink(
                  label: 'Product',
                  id: '${order['product_id']}',
                  onTap: () => openRecord(context, 'product', services, {
                    'product_id': '${order['product_id']}',
                  }),
                ),
            ],
          ),
        ),
        Section(
          title: 'Verified payment and settlement',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              if (payment == null)
                const Text('No verified payment is recorded for this order.')
              else
                ValueView(payment),
              const SizedBox(height: Space.md),
              if (settlement == null)
                const Text('No settlement is recorded for this order.')
              else
                ValueView(settlement),
            ],
          ),
        ),
        Section(
          title: 'Submitted by the parties',
          tag: 'Not proof of payment',
          child: evidence.isEmpty
              ? const Text('Neither party has submitted evidence.')
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [for (final item in evidence) _evidence(context, item)],
                ),
        ),
        Section(
          title: 'Automatic checks',
          tag: 'Not bank confirmation',
          child: checks.isEmpty
              ? const Text('No automatic check has run.')
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    for (final check in checks)
                      Padding(
                        padding: const EdgeInsets.only(bottom: Space.md),
                        child: ValueView(check),
                      ),
                  ],
                ),
        ),
        if (cases.isNotEmpty)
          Section(
            title: 'Review cases',
            child: RecordTable(
              columns: const ['case_id', 'status', 'reasons', 'opened_at', 'closed_at'],
              rows: cases,
              onOpen: (row) =>
                  openRecord(context, 'case', services, {'case_id': '${row['case_id']}'}),
            ),
          ),
        if (history.isNotEmpty)
          Section(
            title: 'History',
            child: RecordTable(
              columns: const ['created_at', 'from_status', 'to_status', 'actor_type', 'reason'],
              rows: history,
            ),
          ),
      ],
    );
  }
}

class OrderPage extends StatelessWidget {
  const OrderPage({required this.orderId, required this.services, super.key});

  final String orderId;
  final AppServices services;

  @override
  Widget build(BuildContext context) {
    final params = {'order_id': orderId};
    final spec = screenById('order');
    return RecordPage(
      title: 'Order',
      subtitle: orderId,
      services: services,
      path: fillPath(spec.objects.single.path, params),
      actions: (order, reload) => [
        ActionBar(
          actions: [
            for (final action in spec.actions)
              if (action.appliesTo(order)) action,
          ],
          services: services,
          params: params,
          onDone: reload,
          extra: [
            for (final action in freezeActionsFor('ORDER', '${order['status']}'))
              (
                freezeLabel('ORDER', action),
                (context) => openFreeze(
                  context,
                  services: services,
                  subjectType: 'ORDER',
                  subjectId: orderId,
                  action: action,
                  currentState: humanize('${order['status']}'),
                ),
              ),
          ],
        ),
      ],
      body: (order, _) => [OrderSections(order: order, services: services)],
    );
  }
}

class CasePage extends StatelessWidget {
  const CasePage({required this.caseId, required this.services, super.key});

  final String caseId;
  final AppServices services;

  @override
  Widget build(BuildContext context) {
    final params = {'case_id': caseId};
    final spec = screenById('case');
    return RecordPage(
      title: 'Payment review',
      subtitle: caseId,
      services: services,
      path: fillPath(spec.objects.single.path, params),
      actions: (data, reload) {
        final record = data['case'] as Map<String, dynamic>;
        return [
          ActionBar(
            actions: [
              for (final action in spec.actions)
                if (action.appliesTo(record)) action,
            ],
            services: services,
            params: params,
            onDone: reload,
          ),
        ];
      },
      body: (data, _) {
        final record = data['case'] as Map<String, dynamic>;
        final order = data['order'] as Map<String, dynamic>;
        return [
          if (spec.note != null)
            Padding(
              padding: const EdgeInsets.only(bottom: Space.md),
              child: Text(spec.note!, style: Theme.of(context).textTheme.bodySmall),
            ),
          Section(
            title: 'Unresolved',
            child: ValueView(
              pick(record, const [
                'status',
                'reasons',
                'detected_paid_amount',
                'payment_shortfall',
                'requested_party',
                'priority',
                'opened_at',
                'closed_at',
              ]),
            ),
          ),
          OrderSections(order: order, services: services),
        ];
      },
    );
  }
}

/// A product report with everything needed to judge it by eye (D-121): the reporter and their
/// files, the product, each listing with its price and payment destinations, the product's
/// orders and the other reports. Every ID opens its record or can be copied.
class ReportPage extends StatelessWidget {
  const ReportPage({required this.reportId, required this.services, super.key});

  final String reportId;
  final AppServices services;

  @override
  Widget build(BuildContext context) {
    final spec = screenById('report');
    return RecordPage(
      title: 'Product report',
      subtitle: reportId,
      services: services,
      path: fillPath(spec.objects.single.path, {'report_id': reportId}),
      actions: (report, reload) => [
        ActionBar(
          actions: [
            for (final action in spec.actions)
              if (action.appliesTo(report)) action,
          ],
          services: services,
          params: {'case_id': '${report['case_id']}'},
          onDone: reload,
        ),
      ],
      body: (report, _) {
        final product = report['product'] as Map<String, dynamic>;
        final files = rowsOf(report['attachments']);
        final listings = rowsOf(report['listings']);
        final orders = rowsOf(report['orders']);
        final others = rowsOf(report['other_reports']);
        return [
          if (spec.note != null)
            Padding(
              padding: const EdgeInsets.only(bottom: Space.md),
              child: Text(spec.note!, style: Theme.of(context).textTheme.bodySmall),
            ),
          Section(
            title: 'Report',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                ValueView(
                  pick(report, const [
                    'report_id',
                    'status',
                    'category',
                    'reason',
                    'case_id',
                    'case_status',
                    'case_blocking',
                    'reported_listing_id',
                    'created_at',
                  ]),
                ),
                _userLink(context, 'Reported by', report['reporter']),
              ],
            ),
          ),
          Section(
            title: 'Files from the reporter',
            child: files.isEmpty
                ? const Text('The reporter sent no files.')
                : Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [for (final file in files) _file(context, file)],
                  ),
          ),
          Section(
            title: 'Product',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                ValueView(
                  pick(product, const ['title', 'status', 'moderation_status', 'product_type']),
                ),
                RecordLink(
                  label: 'Product',
                  id: '${product['product_id']}',
                  onTap: () => openRecord(context, 'product', services, {
                    'product_id': '${product['product_id']}',
                  }),
                ),
                _userLink(context, 'Creator', product['creator']),
              ],
            ),
          ),
          Section(
            title: 'Listings of this product',
            child: listings.isEmpty
                ? const Text('This product has no listings.')
                : Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [for (final listing in listings) _listing(context, listing)],
                  ),
          ),
          Section(
            title: 'Orders of this product',
            child: orders.isEmpty
                ? const Text('Nobody has ordered this product.')
                : Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [for (final order in orders) _order(context, order)],
                  ),
          ),
          if (others.isNotEmpty)
            Section(
              title: 'Other reports on this product',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  for (final other in others)
                    _row(context, [
                      RecordLink(
                        label: 'Report',
                        id: '${other['report_id']}',
                        onTap: () => openRecord(context, 'report', services, {
                          'report_id': '${other['report_id']}',
                        }),
                      ),
                      ValueView(pick(other, const ['status', 'category', 'reason', 'created_at'])),
                      _userLink(context, 'Reported by', other['reporter']),
                    ]),
                ],
              ),
            ),
        ];
      },
    );
  }

  Widget _userLink(BuildContext context, String label, Object? user) {
    final person = user as Map<String, dynamic>;
    final id = '${person['user_id']}';
    return RecordLink(
      label: '$label · ${person['username']} · ${humanize('${person['status']}')}',
      id: id,
      onTap: () => openRecord(context, 'user', services, {'user_id': id}),
    );
  }

  Widget _row(BuildContext context, List<Widget> children) => Padding(
    padding: const EdgeInsets.only(bottom: Space.md),
    child: DecoratedBox(
      decoration: const BoxDecoration(
        border: Border(left: BorderSide(color: Palette.line, width: 3)),
      ),
      child: Padding(
        padding: const EdgeInsets.only(left: Space.md),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: children),
      ),
    ),
  );

  Widget _file(BuildContext context, Map<String, dynamic> file) => _row(context, [
    ValueView(
      pick(file, const [
        'attachment_id',
        'content_type',
        'size_bytes',
        'status',
        'rejection_reason',
      ]),
    ),
    if (file['status'] == 'ACCEPTED')
      Align(
        alignment: Alignment.centerLeft,
        child: OutlinedButton.icon(
          onPressed: () => Navigator.of(context).push(
            MaterialPageRoute<void>(
              builder: (_) => EvidencePage(
                evidenceId: '${file['attachment_id']}',
                services: services,
                attachment: true,
              ),
            ),
          ),
          icon: const Icon(Icons.image_outlined, size: 18),
          label: const Text('View file'),
        ),
      ),
  ]);

  Widget _listing(BuildContext context, Map<String, dynamic> listing) => _row(context, [
    ValueView(
      pick(listing, const ['listing_id', 'status', 'price', 'listing_type', 'published_at']),
    ),
    _userLink(context, 'Seller', listing['seller']),
    const SizedBox(height: Space.sm),
    Text('Payment destinations', style: Theme.of(context).textTheme.titleSmall),
    const SizedBox(height: Space.xs),
    if (rowsOf(listing['payment_destinations']).isEmpty) const Text('None attached.'),
    for (final destination in rowsOf(listing['payment_destinations']))
      Padding(
        padding: const EdgeInsets.only(bottom: Space.sm),
        child: ValueView(destination),
      ),
  ]);

  Widget _order(BuildContext context, Map<String, dynamic> order) => _row(context, [
    RecordLink(
      label: 'Order',
      id: '${order['order_id']}',
      onTap: () => openRecord(context, 'order', services, {'order_id': '${order['order_id']}'}),
    ),
    ValueView(
      pick(order, const [
        'status',
        'amount',
        'payment_route',
        'destination_id',
        'listing_id',
        'created_at',
      ]),
    ),
    _userLink(context, 'Buyer', order['buyer']),
    _userLink(context, 'Seller', order['seller']),
  ]);
}

/// A risk case with what it is about (D-121): why it was opened, the seller, the held listing
/// with its price and payment destinations, and each signal with the order it came from. An order
/// opens with its screenshots and UTRs.
class RiskCasePage extends StatelessWidget {
  const RiskCasePage({required this.caseId, required this.services, super.key});

  final String caseId;
  final AppServices services;

  @override
  Widget build(BuildContext context) {
    final spec = screenById('risk');
    final report = ReportPage(reportId: '', services: services);
    return RecordPage(
      title: 'Risk review',
      subtitle: caseId,
      services: services,
      path: fillPath(spec.objects.single.path, {'case_id': caseId}),
      actions: (data, reload) {
        final record = data['case'] as Map<String, dynamic>;
        return [
          ActionBar(
            actions: [
              for (final action in spec.actions)
                if (action.appliesTo(record)) action,
            ],
            services: services,
            params: {'case_id': caseId},
            onDone: reload,
          ),
        ];
      },
      body: (data, _) {
        final record = data['case'] as Map<String, dynamic>;
        final listing = data['listing'] as Map<String, dynamic>?;
        final product = data['product'] as Map<String, dynamic>?;
        final signals = rowsOf(record['evidence']);
        final orders = rowsOf(data['orders']);
        return [
          if (spec.note != null)
            Padding(
              padding: const EdgeInsets.only(bottom: Space.md),
              child: Text(spec.note!, style: Theme.of(context).textTheme.bodySmall),
            ),
          Section(
            title: 'Why this case was opened',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                ValueView(
                  pick(record, const [
                    'case_id',
                    'status',
                    'reason_code',
                    'risk_class',
                    'blocking',
                    'subject_type',
                    'subject_id',
                    'decision',
                    'created_at',
                    'decided_at',
                  ]),
                ),
                if (data['seller'] != null) report._userLink(context, 'Seller', data['seller']),
              ],
            ),
          ),
          if (rowsOfIds(data['reports']).isNotEmpty)
            Section(
              title: 'Reports in this case',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  for (final id in rowsOfIds(data['reports']))
                    RecordLink(
                      label: 'Report · open for the files, listings and orders',
                      id: id,
                      onTap: () => openRecord(context, 'report', services, {'report_id': id}),
                    ),
                ],
              ),
            ),
          if (listing != null)
            Section(title: 'Held listing', child: report._listing(context, listing)),
          if (rowsOf(data['listings']).isNotEmpty)
            Section(
              title: 'Listings of this product',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  for (final item in rowsOf(data['listings'])) report._listing(context, item),
                ],
              ),
            ),
          if (product != null)
            Section(
              title: 'Product',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  ValueView(
                    pick(product, const ['title', 'status', 'moderation_status', 'product_type']),
                  ),
                  RecordLink(
                    label: 'Product',
                    id: '${product['product_id']}',
                    onTap: () => openRecord(context, 'product', services, {
                      'product_id': '${product['product_id']}',
                    }),
                  ),
                  report._userLink(context, 'Creator', product['creator']),
                ],
              ),
            ),
          Section(
            title: 'Signals behind the risk',
            child: signals.isEmpty
                ? const Text('No signal counts against the seller now.')
                : Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      for (final signal in signals)
                        report._row(context, [
                          ValueView(pick(signal, const ['code', 'severity', 'at', 'listing_id'])),
                          if (signal['order_id'] != null)
                            RecordLink(
                              label: 'Order · open for screenshots and UTRs',
                              id: '${signal['order_id']}',
                              onTap: () => openRecord(context, 'order', services, {
                                'order_id': '${signal['order_id']}',
                              }),
                            ),
                        ]),
                    ],
                  ),
          ),
          if (orders.isNotEmpty)
            Section(
              title: data['case']['subject_type'] == 'PRODUCT'
                  ? 'Orders of this product'
                  : 'Orders behind the signals',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [for (final order in orders) report._order(context, order)],
              ),
            ),
        ];
      },
    );
  }
}

/// D-122 item 1: the order a ticket is about, with the listing, the payment details and both
/// parties' evidence, so nothing more has to be asked for.
class _TicketOrder extends StatefulWidget {
  const _TicketOrder({required this.orderId, required this.services});

  final String orderId;
  final AppServices services;

  @override
  State<_TicketOrder> createState() => _TicketOrderState();
}

class _TicketOrderState extends State<_TicketOrder> {
  late Future<Map<String, dynamic>> _order = _fetch();

  Future<Map<String, dynamic>> _fetch() => widget.services.session.call(
    'GET',
    '/v1/admin/orders/${Uri.encodeComponent(widget.orderId)}',
  );

  @override
  Widget build(BuildContext context) => Section(
    title: 'Order in this ticket',
    child: FutureBuilder<Map<String, dynamic>>(
      future: _order,
      builder: (context, snapshot) {
        if (snapshot.hasError) {
          return LoadFailure(
            snapshot.error!,
            services: widget.services,
            retry: () => setState(() => _order = _fetch()),
          );
        }
        final order = snapshot.data;
        if (order == null) return const LinearProgressIndicator(minHeight: 2);
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            RecordLink(
              label: 'Open the order',
              id: widget.orderId,
              onTap: () =>
                  openRecord(context, 'order', widget.services, {'order_id': widget.orderId}),
            ),
            const SizedBox(height: Space.sm),
            OrderSections(order: order, services: widget.services),
          ],
        );
      },
    ),
  );
}

/// A support conversation in time order, with its composer. Replies keep their revisions.
class TicketPage extends StatelessWidget {
  const TicketPage({required this.ticketId, required this.services, super.key});

  final String ticketId;
  final AppServices services;

  @override
  Widget build(BuildContext context) {
    final params = {'ticket_id': ticketId};
    final spec = screenById('ticket');
    final headerActions = [
      for (final action in spec.actions)
        if (action.path.endsWith('/status') || action.path.endsWith('/priority')) action,
    ];
    return RecordPage(
      title: 'Ticket',
      subtitle: ticketId,
      services: services,
      path: fillPath(spec.objects.single.path, params),
      actions: (ticket, reload) => [
        ActionBar(actions: headerActions, services: services, params: params, onDone: reload),
      ],
      body: (ticket, reload) => [
        Section(
          title: '${ticket['subject']}',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              ValueView(
                pick(ticket, const [
                  'status',
                  'priority',
                  'category',
                  'source',
                  'created_at',
                  'last_message_at',
                ]),
              ),
              const SizedBox(height: Space.sm),
              RecordLink(
                label: 'Customer',
                id: '${ticket['user_id']}',
                onTap: () =>
                    openRecord(context, 'user', services, {'user_id': '${ticket['user_id']}'}),
              ),
            ],
          ),
        ),
        if (ticket['related_order_id'] != null)
          _TicketOrder(orderId: '${ticket['related_order_id']}', services: services),
        Section(
          title: 'Conversation',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (final message in rowsOf(ticket['messages']))
                _MessageBubble(
                  message: message,
                  onEdit: () async {
                    final edit = spec.actions.firstWhere((a) => a.method == 'PATCH');
                    final done = await openAction(
                      context,
                      spec: edit,
                      services: services,
                      params: {...params, 'message_id': '${message['message_id']}'},
                    );
                    if (done) reload();
                  },
                ),
              if (rowsOf(ticket['messages']).isEmpty) const Text('No messages yet.'),
            ],
          ),
        ),
        if (ticket['status'] == 'CLOSED')
          const Section(title: 'Reply', child: Text('This ticket is closed.'))
        else
          _Composer(ticketId: ticketId, services: services, onSent: reload),
      ],
    );
  }
}

class _MessageBubble extends StatelessWidget {
  const _MessageBubble({required this.message, required this.onEdit});

  final Map<String, dynamic> message;
  final VoidCallback onEdit;

  @override
  Widget build(BuildContext context) {
    final staff = message['author_type'] == 'STAFF';
    final revisions = rowsOf(message['revisions'])
      ..sort((a, b) => (a['revision_no'] as int).compareTo(b['revision_no'] as int));
    final current = revisions.isEmpty ? null : revisions.last;
    final attachments = rowsOf(message['attachments']);
    return Align(
      alignment: staff ? Alignment.centerRight : Alignment.centerLeft,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 560),
        child: Container(
          margin: const EdgeInsets.only(bottom: Space.sm),
          padding: const EdgeInsets.all(Space.md),
          decoration: BoxDecoration(
            color: staff ? Palette.cyprusTint : Palette.neutralTint,
            borderRadius: radius,
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(staff ? 'Staff' : 'Customer', style: Theme.of(context).textTheme.labelMedium),
              const SizedBox(height: 2),
              SelectableText('${current?['body'] ?? ''}'),
              const SizedBox(height: Space.xs),
              Text(
                [
                  displayValue(current?['created_at']),
                  if (revisions.length > 1) 'Edited',
                ].join(' · '),
                style: Theme.of(context).textTheme.bodySmall,
              ),
              for (final file in attachments)
                Text(
                  'Attachment: ${file['content_type']}, ${humanize('${file['status']}')}',
                  style: Theme.of(context).textTheme.bodySmall,
                ),
              if (staff)
                Align(
                  alignment: Alignment.centerRight,
                  child: TextButton(onPressed: onEdit, child: const Text('Edit reply')),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Composer extends StatefulWidget {
  const _Composer({required this.ticketId, required this.services, required this.onSent});

  final String ticketId;
  final AppServices services;
  final VoidCallback onSent;

  @override
  State<_Composer> createState() => _ComposerState();
}

class _ComposerState extends State<_Composer> {
  final _body = TextEditingController();
  final _key = FormKey();
  String? _then;
  String? _error;
  bool _busy = false;

  @override
  void dispose() {
    _body.dispose();
    super.dispose();
  }

  Future<void> _send() async {
    final text = _body.text.trim();
    if (text.isEmpty) {
      setState(() => _error = 'Write a reply first.');
      return;
    }
    final body = {'body': text, 'status_after': ?_then};
    setState(() {
      _busy = true;
      _error = null;
    });
    final reply = screenById('ticket').actions.firstWhere((a) => a.path.endsWith('/messages'));
    try {
      await widget.services.session.call(
        reply.method,
        fillPath(reply.path, {'ticket_id': widget.ticketId}),
        body: body,
        headers: {'Idempotency-Key': _key.keyFor(body)},
      );
      if (!mounted) return;
      _body.clear();
      _key.reset();
      showResult(context, 'Reply sent.');
      widget.onSent();
    } on SessionEnded {
      return;
    } on Object catch (error) {
      if (mounted) setState(() => _error = friendly(error));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Section(
    title: 'Reply',
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        TextField(
          controller: _body,
          minLines: 3,
          maxLines: 6,
          maxLength: 4000,
          decoration: const InputDecoration(labelText: 'Message to the customer'),
        ),
        Wrap(
          spacing: Space.sm,
          runSpacing: Space.sm,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            SizedBox(
              width: 240,
              child: DropdownButtonFormField<String>(
                isExpanded: true,
                decoration: const InputDecoration(labelText: 'Then set status'),
                items: const [
                  DropdownMenuItem(child: Text('Leave as it is')),
                  DropdownMenuItem(value: 'IN_PROGRESS', child: Text('In progress')),
                  DropdownMenuItem(value: 'AWAITING_USER', child: Text('Awaiting user')),
                  DropdownMenuItem(value: 'RESOLVED', child: Text('Resolved')),
                ],
                onChanged: (value) => _then = value,
              ),
            ),
            FilledButton(onPressed: _busy ? null : _send, child: const Text('Send reply')),
          ],
        ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: Space.sm),
            child: Text(_error!, style: const TextStyle(color: Palette.danger)),
          ),
      ],
    ),
  );
}
