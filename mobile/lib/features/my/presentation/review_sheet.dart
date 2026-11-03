/// The review composer (UI_SPEC §9 "Reviews"; screen spec §8.16; D-078): a 1–5 star
/// rating, optional text (up to 2,000 characters), the note that a review can't be
/// edited, and "Post review".
///
/// The product comes from the order itself (`GET /v1/orders/{id}`, read only), and the
/// server decides eligibility on `POST /v1/products/{id}/reviews`: the buyer only, a
/// completed and unrefunded purchase, one review per order and product, never one's own
/// product. A refusal shows the server's safe message. One idempotency key per post,
/// reused on a retry, so a retried post never creates a second review.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../../core/network/api_failure.dart';
import '../../../core/network/idempotency.dart';
import '../../../design/design.dart';
import '../../home/data/home_models.dart';
import '../../shared/record_list.dart';
import '../application/my_providers.dart';

/// Resolves to true once the server accepted the review.
Future<bool> showReviewSheet(BuildContext context, {required OrderSummary order}) async =>
    await showStBottomSheet<bool>(
      context,
      title: 'Rate this product',
      builder: (_) => ReviewContent(order: order),
    ) ??
    false;

abstract final class ReviewText {
  static const String final_ = "Reviews can't be edited after posting.";
  static const String chooseRating = 'Choose a rating from 1 to 5 stars.';
  static const String terms = 'Accept the buyer terms to post a review.';
  static const String invalid = 'Check the review and try again.';
  static const int maxText = 2000;
}

class ReviewContent extends ConsumerStatefulWidget {
  const ReviewContent({required this.order, super.key});

  final OrderSummary order;

  @override
  ConsumerState<ReviewContent> createState() => _ReviewContentState();
}

class _ReviewContentState extends ConsumerState<ReviewContent> {
  final TextEditingController _text = TextEditingController();
  final ActionKey _key = ActionKey();
  String? _productId;
  int _rating = 0;
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _text.dispose();
    super.dispose();
  }

  Future<void> _post() async {
    if (_rating == 0) {
      setState(() => _error = ReviewText.chooseRating);
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    final repo = ref.read(myRepositoryProvider);
    try {
      final productId = _productId ??= (await repo.orderProduct(widget.order.orderId)).productId;
      final text = _text.text.trim();
      await repo.postReview(
        productId: productId,
        orderId: widget.order.orderId,
        rating: _rating,
        text: text.isEmpty ? null : text,
        action: _key.next(),
      );
      _key.settle();
      if (mounted) Navigator.of(context).pop(true);
    } on ApiFailure catch (failure) {
      _key.settle(failure);
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = switch (failure.kind) {
          ApiFailureKind.termsNotAccepted => ReviewText.terms,
          ApiFailureKind.validation => ReviewText.invalid,
          _ => AccountText.of(failure),
        };
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: [
        NoteText(widget.order.title, style: AppType.titleS.copyWith(color: colors.textPrimary)),
        const SizedBox(height: Space.s3),
        StStarRatingInput(rating: _rating, onChanged: _busy ? null : (value) => setState(() => _rating = value)),
        const SizedBox(height: Space.s3),
        StTextField(
          label: 'Your review (optional)',
          controller: _text,
          enabled: !_busy,
          minLines: 3,
          maxLines: 6,
          textCapitalization: TextCapitalization.sentences,
          inputFormatters: [LengthLimitingTextInputFormatter(ReviewText.maxText)],
          helper: 'Up to ${ReviewText.maxText} characters',
        ),
        const SizedBox(height: Space.s2),
        const NoteText(ReviewText.final_),
        if (_error != null) ...[
          const SizedBox(height: Space.s2),
          Semantics(
            container: true,
            liveRegion: true,
            child: Text(_error!, style: AppType.bodyS.copyWith(color: colors.errorText)),
          ),
        ],
        const SizedBox(height: Space.s4),
        StButton(label: 'Post review', expand: true, loading: _busy, onPressed: _busy ? null : _post),
        StButton.text(label: 'Cancel', onPressed: _busy ? null : () => Navigator.of(context).pop(false)),
      ],
    );
  }
}
