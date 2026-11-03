/// Refunds (UI_SPEC §9; screen spec §8.15). A buyer asks through Customer Care with proof; this
/// shows the case. The instructed seller gets the amount on hold and an upload for the refund
/// evidence. Status, amounts and instructions are the server's.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/network/idempotency.dart';
import '../../../core/providers.dart';
import '../../../core/security/platform_security.dart';
import '../../../design/design.dart';
import '../../sell/application/upload_flow.dart';
import '../../shared/status_display.dart';
import '../application/order_providers.dart';
import 'evidence_pages.dart';

/// State spec §9.
PillSpec refundStatusPill(String status) => switch (status) {
  'INVESTIGATING' => const PillSpec('Investigating', StatusFamily.info, Symbols.policy_rounded),
  'AWAITING_SELLER_REFUND' => const PillSpec('Awaiting seller refund', StatusFamily.warning, Symbols.schedule_rounded),
  'REFUND_VERIFIED' => const PillSpec('Refund verified', StatusFamily.verified, Symbols.check_circle_rounded),
  'SELLER_DEFAULTED' => const PillSpec('Seller did not refund', StatusFamily.error, Symbols.cancel_rounded),
  'RESOLVED' => const PillSpec('Resolved', StatusFamily.verified, Symbols.check_circle_rounded),
  'REJECTED' => const PillSpec('Rejected', StatusFamily.error, Symbols.cancel_rounded),
  _ => PillSpec(status, StatusFamily.neutral, Symbols.info_rounded),
};

class RefundsPage extends ConsumerWidget {
  const RefundsPage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(refundsProvider);
    final colors = AppColors.of(context);
    final side = Space.pageMargin(MediaQuery.sizeOf(context).width);
    final items = state.value;
    final Widget body;
    if (items != null) {
      body = RefreshIndicator(
        onRefresh: () => ref.refresh(refundsProvider.future),
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
          children: [
            if (items.isEmpty)
              const StStateBlock(
                motif: SpotMotif.tag,
                title: 'No refunds',
                message: 'Ask for a refund through Customer Care, with your proof.',
              ),
            for (final item in items)
              Padding(
                padding: const EdgeInsets.only(bottom: Space.s3),
                child: StCard(
                  semanticLabel: 'Refund for order ${item.orderId}, ${refundStatusPill(item.status).label}',
                  onTap: () => context.push(Routes.myRefund(item.refundId)),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('Order ${item.orderId}', style: AppType.titleS.copyWith(color: colors.textPrimary)),
                      const SizedBox(height: Space.s1),
                      refundStatusPill(item.status).pill(),
                      const SizedBox(height: Space.s1),
                      Text(formatDate(item.createdAt), style: AppType.caption.copyWith(color: colors.textTertiary)),
                    ],
                  ),
                ),
              ),
          ],
        ),
      );
    } else if (state.hasError) {
      body = StErrorState(onRetry: () => ref.invalidate(refundsProvider), message: FailureText.generic);
    } else {
      body = const Center(child: CircularProgressIndicator());
    }
    return ClayScope(
      child: Scaffold(
        appBar: StSubPageTopBar(
          title: 'Refunds',
          leadingIcon: Symbols.arrow_back_rounded,
          leadingLabel: 'Back',
          onLeading: () => context.canPop() ? context.pop() : context.go(Routes.my),
        ),
        body: body,
      ),
    );
  }
}

class RefundPage extends ConsumerStatefulWidget {
  const RefundPage({required this.refundId, super.key});

  final String refundId;

  @override
  ConsumerState<RefundPage> createState() => _RefundPageState();
}

class _RefundPageState extends ConsumerState<RefundPage> {
  final _utr = TextEditingController();
  final _note = TextEditingController();
  late final UploadFlow _upload;
  String? _error;
  String? _key;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    final repository = ref.read(orderRepositoryProvider);
    _upload = UploadFlow(
      picker: ref.read(documentPickerProvider),
      uploader: ref.read(fileUploaderProvider),
      mimeTypes: const [...EvidenceLimits.imageTypes, 'application/pdf'],
      maxBytes: 15 * 1024 * 1024,
      issueTicket: (file, action) => repository.refundUpload(
        widget.refundId,
        fileName: file.name,
        contentType: file.contentType,
        sizeBytes: file.sizeBytes,
        action: action,
      ),
    )..addListener(_changed);
  }

  void _changed() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _utr.dispose();
    _note.dispose();
    _upload
      ..removeListener(_changed)
      ..dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final uploadId = _upload.uploadedId;
    if (uploadId == null) {
      setState(() => _error = 'Add your refund evidence first');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    _key ??= newIdempotencyKey();
    final utr = _utr.text.trim();
    final note = _note.text.trim();
    try {
      await ref
          .read(orderRepositoryProvider)
          .submitRefundEvidence(
            widget.refundId,
            uploadIds: [uploadId],
            utr: utr.isEmpty ? null : utr,
            note: note.isEmpty ? null : note,
            action: IdempotentAction(key: _key),
          );
      _key = null;
      ref
        ..invalidate(refundProvider(widget.refundId))
        ..invalidate(refundsProvider);
      if (mounted) setState(() => _busy = false);
    } on ApiFailure catch (failure) {
      if (!failure.retryable) _key = null;
      if (mounted) {
        setState(() {
          _busy = false;
          _error = FailureText.of(failure);
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final state = ref.watch(refundProvider(widget.refundId));
    final refund = state.value;
    final side = Space.pageMargin(MediaQuery.sizeOf(context).width);
    final Widget body;
    if (refund != null) {
      final amount = refund.refundAmount;
      final hold = refund.amountOnHold;
      body = ListView(
        padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
        children: [
          Text('Order ${refund.orderId}', style: AppType.titleM.copyWith(color: colors.textPrimary)),
          const SizedBox(height: Space.s2),
          Align(alignment: Alignment.centerLeft, child: refundStatusPill(refund.status).pill()),
          if (refund.message.isNotEmpty) ...[
            const SizedBox(height: Space.s2),
            Text(refund.message, style: AppType.bodyL.copyWith(color: colors.textPrimary)),
          ],
          if (amount != null) ...[
            const SizedBox(height: Space.s4),
            MoneyAmount(display: amount.display, size: AmountSize.l, label: 'Refund amount'),
          ],
          if (hold != null) ...[
            const SizedBox(height: Space.s3),
            MoneyAmount(display: hold.display, size: AmountSize.m, label: 'Amount on hold'),
          ],
          if (refund.evidence.isNotEmpty) ...[
            const SizedBox(height: Space.s4),
            Text('Evidence', style: AppType.titleS.copyWith(color: colors.textPrimary)),
            for (final item in refund.evidence)
              Text(switch (item.status) {
                'ACCEPTED' => 'Accepted',
                'REJECTED' => 'Rejected',
                _ => 'Checking file',
              }, style: AppType.bodyM.copyWith(color: colors.textSecondary)),
          ],
          if (refund.sellerMayAddEvidence) ...[
            const SizedBox(height: Space.s4),
            StEvidenceCard(
              state: _upload.state,
              title: 'Refund evidence',
              hint: 'JPEG, PNG or WebP up to 8 MB, PDF up to 15 MB',
              fileName: _upload.fileName,
              sizeLabel: _upload.sizeLabel,
              progress: _upload.progress,
              statusText: _upload.statusText,
              onPick: _busy ? null : () => unawaited(_upload.pickAndUpload()),
              onReplace: _busy ? null : () => unawaited(_upload.pickAndUpload()),
            ),
            const SizedBox(height: Space.s3),
            StTextField(
              label: 'UTR / transaction reference (optional)',
              controller: _utr,
              monospace: true,
              enabled: !_busy,
            ),
            const SizedBox(height: Space.s3),
            StTextField(label: 'Note (optional)', controller: _note, minLines: 2, maxLines: 4, enabled: !_busy),
          ],
          if (_error != null) ...[
            const SizedBox(height: Space.s3),
            StBanner(family: StatusFamily.error, icon: Symbols.error_rounded, message: _error!),
          ],
        ],
      );
    } else if (state.hasError) {
      final failure = state.error;
      body = StErrorState(
        onRetry: () => ref.invalidate(refundProvider(widget.refundId)),
        message: failure is ApiFailure ? FailureText.of(failure) : FailureText.generic,
      );
    } else {
      body = const Center(child: CircularProgressIndicator());
    }
    return SecureScreen(
      security: ref.watch(platformSecurityProvider),
      child: ClayScope(
        child: Scaffold(
          appBar: StSubPageTopBar(
            title: 'Refund',
            leadingIcon: Symbols.arrow_back_rounded,
            leadingLabel: 'Back',
            onLeading: () => context.canPop() ? context.pop() : context.go(Routes.myRefunds),
          ),
          body: body,
          bottomNavigationBar: refund?.sellerMayAddEvidence ?? false
              ? StStickyActionBar(
                  children: [
                    StButton(
                      label: 'Submit refund evidence',
                      expand: true,
                      loading: _busy,
                      onPressed: _busy || _upload.busy ? null : _submit,
                    ),
                  ],
                )
              : null,
        ),
      ),
    );
  }
}
