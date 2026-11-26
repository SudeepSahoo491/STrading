/// Customer Care (UI_SPEC §9; screen spec §8.14; state spec §9; D-078, D-079), opened from
/// the extended floating button on MY (C-9).
///
/// * The ticket list (`GET /v1/support/tickets`): status pill, category, subject and the
///   last update, newest first; primary "New ticket". Above it (owner D-155, change request
///   #20): the Telegram community button, styled like the website's. (The tutorial is the
///   floating button on Home, #21.)
/// * New ticket (`POST /v1/support/tickets`): the ten categories, a subject and a message
///   (the contract's `TicketIn` requires both), up to five attachments through the signed
///   upload, "Send". The thread opens only after the server answered the created ticket;
///   nothing says "sent" before that.
/// * The thread (`GET /v1/support/tickets/{id}`, `POST …/messages`): the user's messages on
///   the right, Customer Care's on the left with the "Customer Care" signature, "Edited"
///   markers, attachment chips with their processing status only (never a file), and the
///   composer pinned at the bottom. A closed ticket takes no message.
/// * Users never choose priority or status, and the priority is never shown (D-078). Works
///   while the account is restricted. Every mutation carries an `Idempotency-Key`, re-sent on a retry.
/// * Leaving a draft asks first; the draft is never sent by leaving.
/// * Staff replies live here, not in the Message Box (owner, C-8 amended for V1, D-102):
///   once a thread with a Customer Care reply was shown, `POST …/replies/read` marks its
///   replies read and MY's dot follows the server's answer; a failed load or acknowledgement
///   leaves them unread.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_svg/flutter_svg.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/network/idempotency.dart';
import '../../../core/providers.dart';
import '../../../design/design.dart';
import '../../sell/application/upload_flow.dart';
import '../../sell/presentation/sell_widgets.dart' show AboveKeyboard, UploadCardView;
import '../../shared/loading.dart';
import '../../shared/record_list.dart';
import '../../shared/screen_parts.dart';
import '../../shared/status_display.dart';
import '../application/support_attachments.dart';
import '../application/support_providers.dart';
import '../data/support_models.dart';

abstract final class SupportText {
  static const String title = 'Customer Care';
  static const String newTicket = 'New ticket';
  static const String telegram = 'Join our Telegram community';
  static const String telegramFailed = "Telegram couldn't be opened. Please try again.";
  static const String emptyTitle = 'No tickets yet';
  static const String emptyMessage =
      'Ask Customer Care about a payment, a purchase, a sale, rewards, a licence or your account.';
  static const String category = 'Category';
  static const String chooseCategory = 'Choose a category';
  static const String subject = 'Subject';
  static const String subjectRequired = 'Add a short subject';
  static const String message = 'Message';
  static const String messageRequired = 'Write your message';
  static const String attachments = 'Attachments';
  static const String addFile = 'Add a file';
  static const String removeFile = 'Remove file';
  static const String send = 'Send';
  static const String filesPending = "Wait for the files to finish uploading, or remove the ones that didn't upload.";
  static const String ticketSent = 'Ticket sent to Customer Care';
  static const String discardTicketTitle = 'Discard this ticket?';
  static const String discardMessageTitle = 'Discard your message?';
  static const String discardBody = "What you wrote isn't sent.";
  static const String discard = 'Discard';
  static const String keepEditing = 'Keep editing';
  static const String you = 'You';
  static const String edited = 'Edited';
  static const String closed = 'This ticket is closed. Open a new ticket if you need more help.';
  static const String writeMessage = 'Write a message';
  static const String attach = 'Attach a file';
  static const String sendMessage = 'Send message';
  static const String priorityNote = 'Customer Care sets the priority and status of every ticket.';
}

/// The ticket status pill (state spec §9). An unknown status cannot reach here: the
/// model refuses it.
PillSpec ticketStatusPill(TicketStatus status) => switch (status) {
  TicketStatus.open => const PillSpec('Open', StatusFamily.info, Symbols.mark_chat_unread_rounded),
  TicketStatus.inProgress => const PillSpec('In progress', StatusFamily.info, Symbols.pending_rounded),
  TicketStatus.awaitingUser => const PillSpec('Waiting for you', StatusFamily.warning, Symbols.reply_rounded),
  TicketStatus.resolved => const PillSpec('Resolved', StatusFamily.verified, Symbols.check_circle_rounded),
  TicketStatus.closed => const PillSpec('Closed', StatusFamily.neutral, Symbols.lock_rounded),
};

/// The wording for a failed send: documented answers keep the server's safe message.
String _sendFailure(ApiFailure failure) => AccountText.of(failure);

// ---------------------------------------------------------------------------------------
// Ticket list
// ---------------------------------------------------------------------------------------

class CustomerCarePage extends ConsumerWidget {
  const CustomerCarePage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(ticketsProvider);
    final notifier = ref.read(ticketsProvider.notifier);
    return RecordPage(
      title: SupportText.title,
      fallback: Routes.my,
      onRefresh: notifier.refresh,
      onNearEnd: notifier.loadMore,
      header: [
        const TelegramCommunityButton(),
        const SizedBox(height: Space.s3),
        StButton(
          label: SupportText.newTicket,
          icon: Symbols.edit_square_rounded,
          expand: true,
          onPressed: () => context.push(Routes.mySupportNew),
        ),
        const SizedBox(height: Space.s4),
      ],
      children: [
        PagedRecords<Ticket>(
          state: state,
          onRetry: notifier.refresh,
          onLoadMore: notifier.loadMore,
          empty: const StStateBlock(
            motif: SpotMotif.ledger,
            title: SupportText.emptyTitle,
            message: SupportText.emptyMessage,
          ),
          row: (ticket) => TicketRow(ticket: ticket),
        ),
      ],
    );
  }
}

/// The Telegram community button (D-155), in the website's Telegram style: a Telegram-blue
/// pill with a soft glow and white text. The link comes from the server, so it can change
/// without an app update; the app opens only https://t.me links.
class TelegramCommunityButton extends ConsumerWidget {
  const TelegramCommunityButton({super.key});

  static const String _icon =
      '<svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path fill="#ffffff" d="M21.6 3.2 2.9 '
      '10.4c-1.3.5-1.3 1.2-.2 1.6l4.8 1.5 1.8 5.6c.2.6.1.9.8.9.5 0 .7-.2 1-.5l2.4-2.3 4.9 3.6c.9.5 1.5.2 '
      '1.8-.8l3.2-15.1c.3-1.3-.5-1.9-1.6-1.4ZM8.3 13.3l10.5-6.6c.5-.3.9-.1.6.2l-8.9 8-.4 3.9-1.8-5.5Z"/></svg>';

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final url = ref.watch(helpResourcesProvider).value?.communityUrl;
    return Semantics(
      button: true,
      enabled: url != null,
      label: SupportText.telegram,
      excludeSemantics: true,
      child: Material(
        color: Colors.transparent,
        child: Ink(
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(Radii.full),
            border: Border.all(color: const Color(0x995CCFFF)),
            gradient: const LinearGradient(colors: [Color(0xFF1677B0), Color(0xFF0E5585)]),
            boxShadow: const [BoxShadow(color: Color(0x7322A0D9), blurRadius: 14)],
          ),
          child: InkWell(
            borderRadius: BorderRadius.circular(Radii.full),
            onTap: url == null
                ? null
                : () async {
                    final opened = await ref.read(platformSecurityProvider).openCommunity(url);
                    if (!opened && context.mounted) showStSnackbar(context, SupportText.telegramFailed);
                  },
            child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: Sizes.touch),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    SvgPicture.string(_icon, width: 20, height: 20),
                    const SizedBox(width: Space.s2),
                    Flexible(
                      child: Text(
                        SupportText.telegram,
                        style: AppType.labelL.copyWith(color: Colors.white),
                        textAlign: TextAlign.center,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class TicketRow extends StatelessWidget {
  const TicketRow({required this.ticket, super.key});

  final Ticket ticket;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final pill = ticketStatusPill(ticket.status);
    final updated = formatDateTime(ticket.lastMessageAt);
    return Semantics(
      container: true,
      button: true,
      label: '${ticket.subject}, ${ticket.category.label}, ${pill.label}, updated $updated',
      excludeSemantics: true,
      child: InkWell(
        onTap: () => context.push(Routes.mySupportTicket(ticket.ticketId)),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(ticket.subject, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                    const SizedBox(height: Space.s1),
                    Text(
                      '${ticket.category.label} · Updated $updated',
                      style: AppType.bodyS.copyWith(color: colors.textSecondary),
                    ),
                    const SizedBox(height: Space.s2),
                    pill.pill(),
                  ],
                ),
              ),
              const SizedBox(width: Space.s2),
              const Icon(Symbols.chevron_right_rounded),
            ],
          ),
        ),
      ),
    );
  }
}

// ---------------------------------------------------------------------------------------
// New ticket
// ---------------------------------------------------------------------------------------

class NewTicketPage extends ConsumerStatefulWidget {
  const NewTicketPage({this.relatedOrderId, super.key});

  /// The order this ticket is about, when it was opened from one.
  final String? relatedOrderId;

  @override
  ConsumerState<NewTicketPage> createState() => _NewTicketPageState();
}

class _NewTicketPageState extends ConsumerState<NewTicketPage> {
  final TextEditingController _subject = TextEditingController();
  final TextEditingController _message = TextEditingController();
  final ActionKey _key = ActionKey();
  late final AttachmentTray _tray;
  late TicketCategory? _category = widget.relatedOrderId == null ? null : TicketCategory.payment;
  bool _checked = false;
  bool _sending = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    // Created up front, so dispose never reads a provider while unmounting.
    _tray = AttachmentTray(
      picker: ref.read(documentPickerProvider),
      uploader: ref.read(fileUploaderProvider),
      repository: ref.read(supportRepositoryProvider),
    );
  }

  @override
  void dispose() {
    _subject.dispose();
    _message.dispose();
    _tray.dispose();
    super.dispose();
  }

  bool get _hasDraft =>
      _category != null || _subject.text.trim().isNotEmpty || _message.text.trim().isNotEmpty || !_tray.isEmpty;

  void _leave() => context.canPop() ? context.pop() : context.go(Routes.mySupport);

  Future<void> _close() async {
    if (_sending) return;
    if (!_hasDraft) {
      _leave();
      return;
    }
    final discard = await showStConfirmDialog(
      context,
      title: SupportText.discardTicketTitle,
      message: SupportText.discardBody,
      confirmLabel: SupportText.discard,
      cancelLabel: SupportText.keepEditing,
    );
    if (discard && mounted) _leave();
  }

  Future<void> _send() async {
    setState(() {
      _checked = true;
      _error = null;
    });
    final category = _category;
    final subject = _subject.text.trim();
    final message = _message.text.trim();
    if (category == null || subject.isEmpty || message.isEmpty) return;
    if (!_tray.readyToSend) {
      setState(() => _error = SupportText.filesPending);
      return;
    }
    setState(() => _sending = true);
    try {
      final detail = await ref
          .read(supportRepositoryProvider)
          .create(
            category: category,
            subject: subject,
            message: message,
            uploadIds: _tray.uploadIds,
            relatedOrderId: widget.relatedOrderId,
            action: _key.next(),
          );
      _key.settle();
      _tray.clear();
      ref.invalidate(ticketsProvider);
      if (!mounted) return;
      showStSnackbar(context, SupportText.ticketSent);
      context.replace(Routes.mySupportTicket(detail.ticket.ticketId));
    } on ApiFailure catch (failure) {
      _key.settle(failure);
      if (mounted) {
        setState(() {
          _sending = false;
          _error = _sendFailure(failure);
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final side = recordSideMargin(context);
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) unawaited(_close());
      },
      child: ClayScope(
        child: Scaffold(
          appBar: StSubPageTopBar(
            title: SupportText.newTicket,
            leadingIcon: Symbols.close_rounded,
            leadingLabel: 'Close',
            onLeading: () => unawaited(_close()),
          ),
          body: ListView(
            padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
            children: [
              const OfflineBanner(),
              const SectionHeading(SupportText.category),
              if (_checked && _category == null) ...[
                const _FieldError(SupportText.chooseCategory),
                const SizedBox(height: Space.s2),
              ],
              for (final category in TicketCategory.values) ...[
                StSelectCard(
                  title: category.label,
                  selected: _category == category,
                  onTap: _sending ? null : () => setState(() => _category = category),
                ),
                const SizedBox(height: Space.s2),
              ],
              const SizedBox(height: Space.s2),
              StTextField(
                label: SupportText.subject,
                controller: _subject,
                enabled: !_sending,
                textCapitalization: TextCapitalization.sentences,
                inputFormatters: [LengthLimitingTextInputFormatter(SupportLimits.subjectMax)],
                errorText: _checked && _subject.text.trim().isEmpty ? SupportText.subjectRequired : null,
                onChanged: (_) => setState(() {}),
              ),
              const SizedBox(height: Space.s4),
              StTextField(
                label: SupportText.message,
                controller: _message,
                enabled: !_sending,
                minLines: 4,
                maxLines: 10,
                keyboardType: TextInputType.multiline,
                textCapitalization: TextCapitalization.sentences,
                inputFormatters: [LengthLimitingTextInputFormatter(SupportLimits.messageMax)],
                errorText: _checked && _message.text.trim().isEmpty ? SupportText.messageRequired : null,
                onChanged: (_) => setState(() {}),
              ),
              const SectionHeading(SupportText.attachments),
              AttachmentTrayView(tray: _tray, enabled: !_sending),
              const SizedBox(height: Space.s4),
              NoteText(SupportText.priorityNote, style: AppType.caption.copyWith(color: colors.textTertiary)),
            ],
          ),
          bottomNavigationBar: AboveKeyboard(
            child: StStickyActionBar(
              children: [
                if (_error != null)
                  Semantics(
                    container: true,
                    liveRegion: true,
                    child: Text(_error!, style: AppType.bodyS.copyWith(color: colors.errorText)),
                  ),
                StButton(
                  label: SupportText.send,
                  icon: Symbols.send_rounded,
                  expand: true,
                  loading: _sending,
                  onPressed: _sending ? null : () => unawaited(_send()),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _FieldError extends StatelessWidget {
  const _FieldError(this.text);

  final String text;

  @override
  Widget build(BuildContext context) => Semantics(
    container: true,
    liveRegion: true,
    child: Text(text, style: AppType.bodyS.copyWith(color: AppColors.of(context).errorText)),
  );
}

/// The upload cards of a draft with "Add a file" (at most five, D-078).
class AttachmentTrayView extends StatelessWidget {
  const AttachmentTrayView({required this.tray, this.enabled = true, super.key});

  final AttachmentTray tray;
  final bool enabled;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: tray,
    builder: (context, _) {
      final colors = AppColors.of(context);
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final flow in tray.flows) ...[
            UploadCardView(
              flow: flow,
              title: SupportText.attachments,
              hint: SupportFileHint.text,
              canReplace: false,
              onPick: () => tray.remove(flow),
              onRetry: () => unawaited(tray.retry(flow)),
            ),
            Align(
              alignment: Alignment.centerRight,
              child: StButton.text(
                label: SupportText.removeFile,
                icon: Symbols.delete_rounded,
                onPressed: enabled ? () => tray.remove(flow) : null,
              ),
            ),
            const SizedBox(height: Space.s2),
          ],
          StButton.secondary(
            label: SupportText.addFile,
            icon: Symbols.attach_file_rounded,
            onPressed: enabled && tray.canAdd ? () => unawaited(tray.add()) : null,
          ),
          const SizedBox(height: Space.s2),
          NoteText(SupportFileHint.text, style: AppType.caption.copyWith(color: colors.textTertiary)),
        ],
      );
    },
  );
}

// ---------------------------------------------------------------------------------------
// Thread
// ---------------------------------------------------------------------------------------

class TicketThreadPage extends ConsumerStatefulWidget {
  const TicketThreadPage({required this.ticketId, super.key});

  final String ticketId;

  @override
  ConsumerState<TicketThreadPage> createState() => _TicketThreadPageState();
}

class _TicketThreadPageState extends ConsumerState<TicketThreadPage> {
  final TextEditingController _message = TextEditingController();
  final ScrollController _scroll = ScrollController();
  final ActionKey _key = ActionKey();
  late final AttachmentTray _tray;
  bool _sending = false;
  String? _error;
  int _shown = 0;

  /// The thread length last acknowledged as read (D-102); null before the first one.
  int? _acknowledged;
  bool _acknowledging = false;

  @override
  void initState() {
    super.initState();
    // Created up front, so dispose never reads a provider while unmounting.
    _tray = AttachmentTray(
      picker: ref.read(documentPickerProvider),
      uploader: ref.read(fileUploaderProvider),
      repository: ref.read(supportRepositoryProvider),
    );
  }

  @override
  void dispose() {
    _message.dispose();
    _scroll.dispose();
    _tray.dispose();
    super.dispose();
  }

  bool get _hasDraft => _message.text.trim().isNotEmpty || !_tray.isEmpty;

  void _leave() => context.canPop() ? context.pop() : context.go(Routes.mySupport);

  Future<void> _close() async {
    if (_sending) return;
    if (!_hasDraft) {
      _leave();
      return;
    }
    final discard = await showStConfirmDialog(
      context,
      title: SupportText.discardMessageTitle,
      message: SupportText.discardBody,
      confirmLabel: SupportText.discard,
      cancelLabel: SupportText.keepEditing,
    );
    if (discard && mounted) _leave();
  }

  Future<void> _send() async {
    final message = _message.text.trim();
    if (message.isEmpty) return;
    if (!_tray.readyToSend) {
      setState(() => _error = SupportText.filesPending);
      return;
    }
    setState(() {
      _sending = true;
      _error = null;
    });
    try {
      final detail = await ref
          .read(supportRepositoryProvider)
          .postMessage(widget.ticketId, message: message, uploadIds: _tray.uploadIds, action: _key.next());
      _key.settle();
      _tray.clear();
      _message.clear();
      ref.read(ticketDetailProvider(widget.ticketId).notifier).show(detail);
      ref.invalidate(ticketsProvider);
      if (mounted) setState(() => _sending = false);
    } on ApiFailure catch (failure) {
      _key.settle(failure);
      if (mounted) {
        setState(() {
          _sending = false;
          _error = _sendFailure(failure);
        });
      }
    }
  }

  /// Marks the shown thread's staff replies read on the server, after it was presented;
  /// the dot on MY then follows the server's answer. A failure changes nothing: the reply
  /// stays unread and is acknowledged on the next successful load.
  void _acknowledgeReplies(TicketDetail detail) {
    final count = detail.messages.length;
    if (_acknowledging || _acknowledged == count) return;
    if (!detail.messages.any((m) => m.author == MessageAuthor.customerCare)) return;
    _acknowledging = true;
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      try {
        final remaining = await ref.read(supportRepositoryProvider).markRepliesRead(widget.ticketId);
        if (!mounted) return;
        _acknowledged = count;
        ref.read(replyStatusProvider.notifier).serverStatus(remaining);
      } on ApiFailure {
        // Left unread; the next load tries again.
      } finally {
        _acknowledging = false;
      }
    });
  }

  /// Keeps the newest message in view when the thread grows.
  void _followNewest(int count) {
    if (count == _shown) return;
    _shown = count;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) _scroll.jumpTo(_scroll.position.maxScrollExtent);
    });
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(ticketDetailProvider(widget.ticketId));
    final notifier = ref.read(ticketDetailProvider(widget.ticketId).notifier);
    final detail = state.value;
    final side = recordSideMargin(context);
    final Widget body;
    if (detail == null) {
      final failure = state.failure;
      body = ListView(
        padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
        children: [
          const OfflineBanner(),
          if (state.phase == LoadPhase.failed && failure != null)
            failureState(failure, notifier.refresh)
          else
            const DelayedSkeleton(child: SkeletonRows()),
        ],
      );
    } else {
      _followNewest(detail.messages.length);
      _acknowledgeReplies(detail);
      body = ReconnectRefresher(
        onReconnect: notifier.refresh,
        child: RefreshIndicator(
          onRefresh: notifier.refresh,
          child: ListView(
            controller: _scroll,
            physics: const AlwaysScrollableScrollPhysics(),
            padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s6),
            children: [
              const OfflineBanner(),
              _TicketHeader(ticket: detail.ticket),
              const SizedBox(height: Space.s4),
              for (final message in detail.messages) ...[
                MessageBubble(message: message),
                const SizedBox(height: Space.s3),
              ],
            ],
          ),
        ),
      );
    }
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) unawaited(_close());
      },
      child: ClayScope(
        child: Scaffold(
          appBar: StSubPageTopBar(
            title: SupportText.title,
            leadingIcon: Symbols.arrow_back_rounded,
            leadingLabel: 'Back',
            onLeading: () => unawaited(_close()),
          ),
          body: body,
          bottomNavigationBar: detail == null
              ? null
              : AboveKeyboard(
                  child: detail.acceptsMessages
                      ? _Composer(
                          controller: _message,
                          tray: _tray,
                          sending: _sending,
                          error: _error,
                          onChanged: () => setState(() {}),
                          onSend: () => unawaited(_send()),
                        )
                      : const _ClosedNote(),
                ),
        ),
      ),
    );
  }
}

class _TicketHeader extends StatelessWidget {
  const _TicketHeader({required this.ticket});

  final Ticket ticket;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final pill = ticketStatusPill(ticket.status);
    return StCard(
      child: Semantics(
        container: true,
        label: '${ticket.subject}, ${ticket.category.label}, ${pill.label}, opened ${formatDateTime(ticket.createdAt)}',
        excludeSemantics: true,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(ticket.subject, style: AppType.titleM.copyWith(color: colors.textPrimary)),
            const SizedBox(height: Space.s1),
            Text(
              '${ticket.category.label} · Opened ${formatDateTime(ticket.createdAt)}',
              style: AppType.bodyS.copyWith(color: colors.textSecondary),
            ),
            const SizedBox(height: Space.s2),
            pill.pill(),
          ],
        ),
      ),
    );
  }
}

/// One message: the user's on the right (flat Cyprus tint), Customer Care's on the left
/// (flat Sand Light with the `support_agent` tile and the signature).
class MessageBubble extends StatelessWidget {
  const MessageBubble({required this.message, super.key});

  final SupportMessage message;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final mine = message.author == MessageAuthor.user;
    final time = formatDateTime(message.createdAt);
    final author = mine ? SupportText.you : SupportText.title;
    final attachments = [
      for (final a in message.attachments) '${fileKindLabel(a.contentType)}, ${attachmentStatusText(a)}',
    ];
    final label = [
      '$author, $time',
      message.body,
      if (message.edited) SupportText.edited,
      if (attachments.isNotEmpty) 'Attachments: ${attachments.join('; ')}',
    ].join('. ');
    final bubble = Container(
      padding: const EdgeInsets.all(Space.s3),
      decoration: BoxDecoration(
        color: mine ? colors.primaryContainer : colors.surface,
        border: mine ? null : Border.all(color: colors.hairline),
        borderRadius: BorderRadius.only(
          topLeft: const Radius.circular(Radii.md),
          topRight: const Radius.circular(Radii.md),
          bottomLeft: Radius.circular(mine ? Radii.md : Radii.xs),
          bottomRight: Radius.circular(mine ? Radii.xs : Radii.md),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (!mine) ...[
            Text(SupportText.title, style: AppType.labelM.copyWith(color: colors.primary)),
            const SizedBox(height: Space.s1),
          ],
          Text(message.body, style: AppType.bodyM.copyWith(color: colors.textPrimary)),
          for (final attachment in message.attachments) ...[
            const SizedBox(height: Space.s2),
            AttachmentChip(attachment: attachment),
          ],
          const SizedBox(height: Space.s1),
          Text(
            message.edited ? '$time · ${SupportText.edited}' : time,
            style: AppType.caption.copyWith(color: colors.textTertiary),
          ),
        ],
      ),
    );
    return Semantics(
      container: true,
      label: label,
      excludeSemantics: true,
      child: Row(
        mainAxisAlignment: mine ? MainAxisAlignment.end : MainAxisAlignment.start,
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [
          if (!mine) ...[
            Container(
              width: 32,
              height: 32,
              decoration: BoxDecoration(color: colors.primary, borderRadius: BorderRadius.circular(Radii.md)),
              child: Icon(Symbols.support_agent_rounded, size: 18, color: colors.accent),
            ),
            const SizedBox(width: Space.s2),
          ],
          Flexible(
            child: ConstrainedBox(
              constraints: BoxConstraints(maxWidth: MediaQuery.sizeOf(context).width * 0.8),
              child: bubble,
            ),
          ),
        ],
      ),
    );
  }
}

/// "PDF", "Image", "Video" or "Audio" from the server's content type.
String fileKindLabel(String contentType) => switch (contentType) {
  'application/pdf' => 'PDF',
  final t when t.startsWith('image/') => 'Image',
  final t when t.startsWith('video/') => 'Video',
  final t when t.startsWith('audio/') => 'Audio',
  _ => 'File',
};

IconData _fileIcon(String contentType) => switch (contentType) {
  'application/pdf' => Symbols.picture_as_pdf_rounded,
  final t when t.startsWith('image/') => Symbols.image_rounded,
  final t when t.startsWith('video/') => Symbols.movie_rounded,
  final t when t.startsWith('audio/') => Symbols.music_note_rounded,
  _ => Symbols.description_rounded,
};

/// An attachment's metadata and processing status; never a link or a download (D-078).
class AttachmentChip extends StatelessWidget {
  const AttachmentChip({required this.attachment, super.key});

  final SupportAttachment attachment;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final rejected = attachment.status == AttachmentStatus.rejected;
    final status = attachmentStatusText(attachment);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: Space.s2, vertical: Space.s1),
      decoration: BoxDecoration(color: colors.surfaceInset, borderRadius: BorderRadius.circular(Radii.sm)),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(_fileIcon(attachment.contentType), size: 18, color: colors.textSecondary),
          const SizedBox(width: Space.s1),
          Flexible(
            child: Text(
              '${fileKindLabel(attachment.contentType)} · ${formatFileSize(attachment.sizeBytes)} · $status',
              style: AppType.bodyS.copyWith(color: rejected ? colors.errorText : colors.textSecondary),
            ),
          ),
        ],
      ),
    );
  }
}

class _Composer extends StatelessWidget {
  const _Composer({
    required this.controller,
    required this.tray,
    required this.sending,
    required this.error,
    required this.onChanged,
    required this.onSend,
  });

  final TextEditingController controller;
  final AttachmentTray tray;
  final bool sending;
  final String? error;
  final VoidCallback onChanged;
  final VoidCallback onSend;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final side = recordSideMargin(context);
    return Material(
      color: colors.surface,
      child: SafeArea(
        top: false,
        child: ListenableBuilder(
          listenable: tray,
          builder: (context, _) => Padding(
            padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s2),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final flow in tray.flows) _ComposerFile(flow: flow, tray: tray, enabled: !sending),
                if (error != null)
                  Padding(
                    padding: const EdgeInsets.only(bottom: Space.s1),
                    child: Semantics(
                      container: true,
                      liveRegion: true,
                      child: Text(error!, style: AppType.bodyS.copyWith(color: colors.errorText)),
                    ),
                  ),
                Row(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    StFloatingIconButton(
                      icon: Symbols.attach_file_rounded,
                      semanticLabel: SupportText.attach,
                      onPressed: !sending && tray.canAdd ? () => unawaited(tray.add()) : null,
                    ),
                    const SizedBox(width: Space.s2),
                    Expanded(
                      child: StTextField(
                        label: SupportText.writeMessage,
                        controller: controller,
                        enabled: !sending,
                        minLines: 1,
                        maxLines: 5,
                        keyboardType: TextInputType.multiline,
                        textCapitalization: TextCapitalization.sentences,
                        inputFormatters: [LengthLimitingTextInputFormatter(SupportLimits.messageMax)],
                        onChanged: (_) => onChanged(),
                      ),
                    ),
                    const SizedBox(width: Space.s2),
                    StFloatingIconButton(
                      icon: Symbols.send_rounded,
                      semanticLabel: SupportText.sendMessage,
                      onPressed: !sending && controller.text.trim().isNotEmpty ? onSend : null,
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// A compact attachment row in the composer, bound to its upload.
class _ComposerFile extends StatelessWidget {
  const _ComposerFile({required this.flow, required this.tray, required this.enabled});

  final UploadFlow flow;
  final AttachmentTray tray;
  final bool enabled;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final failed = flow.state == EvidenceState.failed || flow.state == EvidenceState.rejected;
    final text = [
      flow.fileName ?? '',
      if (flow.state == EvidenceState.uploading) '${(flow.progress * 100).round()} %' else flow.statusText ?? '',
    ].where((t) => t.isNotEmpty).join(' · ');
    return Padding(
      padding: const EdgeInsets.only(bottom: Space.s1),
      child: Row(
        children: [
          Icon(Symbols.attach_file_rounded, size: 18, color: colors.textSecondary),
          const SizedBox(width: Space.s1),
          Expanded(
            child: Semantics(
              container: true,
              child: Text(text, style: AppType.bodyS.copyWith(color: failed ? colors.errorText : colors.textSecondary)),
            ),
          ),
          if (failed && flow.state == EvidenceState.failed)
            StButton.text(label: 'Try again', onPressed: enabled ? () => unawaited(tray.retry(flow)) : null),
          StButton.text(label: SupportText.removeFile, onPressed: enabled ? () => tray.remove(flow) : null),
        ],
      ),
    );
  }
}

class _ClosedNote extends StatelessWidget {
  const _ClosedNote();

  @override
  Widget build(BuildContext context) => StStickyActionBar(
    children: [
      const NoteText(SupportText.closed),
      StButton.secondary(
        label: SupportText.newTicket,
        expand: true,
        onPressed: () => context.pushReplacement(Routes.mySupportNew),
      ),
    ],
  );
}
