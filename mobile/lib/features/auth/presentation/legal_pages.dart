/// Reading the Terms & Conditions and Privacy Policy (screen spec §1.6, §1.7, §8.13; D-109). The
/// text is the server's, word for word. At the gate the reader asks for a full scroll, and the
/// gate's "Accept & Continue" records acceptance of the exact version that was shown.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/network/api_failure.dart';
import '../../../design/design.dart';
import '../../shared/active_order.dart';
import '../../shared/status_display.dart';
import '../application/auth_providers.dart';
import '../application/session_controller.dart';
import '../data/auth_models.dart';

/// One document at a time. `autoDispose`, so a new version is always re-read.
final legalDocumentProvider = FutureProvider.autoDispose.family<LegalDocument, String>(
  (ref, documentType) => ref.watch(authRepositoryProvider).legalDocument(documentType),
  retry: noProviderRetry,
);

/// The documents read to the end in this visit to the gate, by "type:version".
class ReadDocuments extends Notifier<Set<String>> {
  @override
  Set<String> build() => const {};

  void mark(String documentType, String version) => state = {...state, '$documentType:$version'};
}

final readDocumentsProvider = NotifierProvider<ReadDocuments, Set<String>>(ReadDocuments.new);

/// Renders the small formatting the texts use: `###` headings, `- ` bullets and `**bold**`.
class LegalText extends StatelessWidget {
  const LegalText({required this.body, super.key});

  final String body;

  List<TextSpan> _spans(String line, TextStyle style) {
    final parts = line.split('**');
    return [
      for (var i = 0; i < parts.length; i++)
        if (parts[i].isNotEmpty)
          TextSpan(
            text: parts[i],
            style: i.isOdd ? style.copyWith(fontWeight: FontWeight.w600) : style,
          ),
    ];
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final style = AppType.bodyL.copyWith(color: colors.textPrimary);
    final children = <Widget>[];
    for (final line in body.split('\n')) {
      if (line.trim().isEmpty) {
        children.add(const SizedBox(height: Space.s3));
      } else if (line.startsWith('### ')) {
        children
          ..add(const SizedBox(height: Space.s2))
          ..add(
            Semantics(
              header: true,
              child: Text(line.substring(4), style: AppType.titleM.copyWith(color: colors.textPrimary)),
            ),
          )
          ..add(const SizedBox(height: Space.s1));
      } else if (line.startsWith('- ')) {
        children.add(
          Padding(
            padding: const EdgeInsets.only(left: Space.s2, top: Space.s1),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text('•  ', style: style),
                Expanded(child: Text.rich(TextSpan(children: _spans(line.substring(2), style)))),
              ],
            ),
          ),
        );
      } else {
        children.add(Text.rich(TextSpan(children: _spans(line, style))));
      }
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: children);
  }
}

/// The reader from the terms gate: scroll to the end, then "I have read this".
class TermsReaderPage extends ConsumerStatefulWidget {
  const TermsReaderPage({required this.documentType, super.key});

  final String documentType;

  @override
  ConsumerState<TermsReaderPage> createState() => _TermsReaderPageState();
}

class _TermsReaderPageState extends ConsumerState<TermsReaderPage> {
  bool _reachedEnd = false;

  bool _onScroll(ScrollMetrics metrics) {
    if (!_reachedEnd && metrics.extentAfter < 24) setState(() => _reachedEnd = true);
    return false;
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(legalDocumentProvider(widget.documentType));
    final document = state.value;
    final side = Space.pageMargin(MediaQuery.sizeOf(context).width);
    final Widget body;
    if (document != null) {
      // A short text on a tall screen never scrolls: there is nothing left to reach.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        final position = PrimaryScrollController.maybeOf(context);
        if (mounted && position != null && position.hasClients) _onScroll(position.position);
      });
      body = NotificationListener<ScrollNotification>(
        onNotification: (notification) => _onScroll(notification.metrics),
        child: SingleChildScrollView(
          primary: true,
          padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
          child: LegalText(body: document.body),
        ),
      );
    } else if (state.hasError) {
      body = StErrorState(
        onRetry: () => ref.invalidate(legalDocumentProvider(widget.documentType)),
        message: FailureText.generic,
      );
    } else {
      body = const Center(child: CircularProgressIndicator());
    }
    return ClayScope(
      child: Scaffold(
        appBar: StSubPageTopBar(
          title: document?.title ?? 'Document',
          leadingIcon: Symbols.arrow_back_rounded,
          leadingLabel: 'Back',
          onLeading: () => context.canPop() ? context.pop() : context.go(Routes.terms),
        ),
        body: body,
        bottomNavigationBar: document == null
            ? null
            : StStickyActionBar(
                children: [
                  if (!_reachedEnd)
                    Center(
                      child: Text(
                        'Scroll to the end to continue',
                        style: AppType.bodyS.copyWith(color: AppColors.of(context).textSecondary),
                      ),
                    ),
                  StButton(
                    label: 'I have read this',
                    expand: true,
                    onPressed: _reachedEnd
                        ? () {
                            ref.read(readDocumentsProvider.notifier).mark(document.documentType, document.version);
                            context.canPop() ? context.pop() : context.go(Routes.terms);
                          }
                        : null,
                  ),
                ],
              ),
      ),
    );
  }
}

/// The behaviour rules every customer agrees to live by (UI_SPEC §2).
class BehaviourRulesCard extends StatelessWidget {
  const BehaviourRulesCard({super.key});

  static const List<String> rules = [
    'Late seller evidence: 2 behaviour points are deducted at 12 hours, at 48 hours and every 24 hours after that.',
    'At 4 points your account is restricted until our team reviews it.',
    'False payment references: from the third incident, a penalty may be applied to your account.',
    "If referred accounts are restricted for fraudulent activity, the referrer's account may also be frozen in some cases.",
  ];

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return StCard(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('Behaviour rules', style: AppType.titleS.copyWith(color: colors.textPrimary)),
          const SizedBox(height: Space.s2),
          for (final rule in rules)
            Padding(
              padding: const EdgeInsets.only(bottom: Space.s1),
              child: Text(rule, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
            ),
        ],
      ),
    );
  }
}

/// "Accept & Continue": records each document in order. The server's answer moves the session.
Future<String?> acceptDocuments(WidgetRef ref, List<RequiredDocument> documents) async {
  try {
    final repository = ref.read(authRepositoryProvider);
    Account? latest;
    for (final document in documents) {
      latest = await repository.acceptDocument(documentType: document.documentType, version: document.version);
    }
    if (latest != null) ref.read(sessionControllerProvider.notifier).accountRefreshed(latest);
    return null;
  } on ApiFailure catch (failure) {
    return FailureText.of(failure);
  }
}
