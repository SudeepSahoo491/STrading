/// Order, evidence and refund calls (API_CONTRACT §6, §7, §9). The body carries only what the
/// contract lets a client say: the listing and route at Buy, and the customer's own typed
/// evidence. Prices, rewards, destinations and every decision stay on the server. Each mutation
/// carries an `Idempotency-Key`; the caller keeps one per user action and re-sends it on a retry.
/// Order creation, evidence and refund evidence also carry the integrity token: the server refuses
/// them without it.
library;

import '../../../core/files/file_uploader.dart';
import '../../../core/network/api_client.dart';
import '../../../core/network/api_paths.dart';
import '../../../core/network/idempotency.dart';
import '../../../core/network/json_fields.dart';
import 'order_models.dart';

class OrderRepository {
  OrderRepository(this._api);

  final ApiClient _api;

  /// `POST /v1/orders`: locks the listing on the server and freezes one instruction.
  Future<OrderDetail> create({
    required String listingId,
    required String paymentRoute,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.orders,
      body: {'listing_id': listingId, 'payment_route': paymentRoute},
      action: action,
      integrity: true,
    );
    return OrderDetail.fromJson(response.data);
  }

  Future<OrderDetail> order(String orderId) async =>
      OrderDetail.fromJson((await _api.get(ApiPaths.order(orderId))).data);

  Future<UploadTicket> evidenceUpload(
    String orderId, {
    required String fileName,
    required String contentType,
    required int sizeBytes,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.orderEvidenceUploads(orderId),
      body: {'content_type': contentType, 'file_name': fileName, 'size_bytes': sizeBytes},
      action: action,
      integrity: true,
    );
    return UploadTicket.fromJson(response.data);
  }

  /// The customer's own record of the payment. Returns the server's message.
  Future<String> submitEvidence(
    String orderId, {
    required bool buyer,
    required String utr,
    int? amountPaise,
    required String paymentRoute,
    required String uploadId,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      buyer ? ApiPaths.orderBuyerEvidence(orderId) : ApiPaths.orderSellerEvidence(orderId),
      body: {'utr': utr, 'amount_paise': ?amountPaise, 'payment_route': paymentRoute, 'upload_id': uploadId},
      action: action,
      integrity: true,
    );
    return response.object.str('message');
  }

  Future<void> cancel(
    String orderId, {
    required String reasonCode,
    String? reasonText,
    required IdempotentAction action,
  }) => _api.send(
    'POST',
    ApiPaths.orderCancel(orderId),
    body: {'reason_code': reasonCode, 'reason_text': ?reasonText},
    action: action,
  );

  /// A review signal only: it never stops the deadline (D-059).
  Future<void> paymentNotReceived(String orderId, {String? note, required IdempotentAction action}) =>
      _api.send('POST', ApiPaths.orderPaymentNotReceived(orderId), body: {'note': ?note}, action: action);

  /// Asks staff to review a held order (D-068). Returns the server's message.
  Future<String> requestHelp(String orderId, {required IdempotentAction action}) async {
    final response = await _api.send('POST', ApiPaths.orderHelp(orderId), action: action);
    return response.object.optStr('message') ?? '';
  }

  Future<UploadTicket> reviewUpload(
    String caseId, {
    required String fileName,
    required String contentType,
    required int sizeBytes,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.reviewEvidenceUploads(caseId),
      body: {'content_type': contentType, 'file_name': fileName, 'size_bytes': sizeBytes},
      action: action,
      integrity: true,
    );
    return UploadTicket.fromJson(response.data);
  }

  Future<String> submitAdditionalEvidence(
    String caseId, {
    required List<String> uploadIds,
    String? utr,
    String? note,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.reviewAdditionalEvidence(caseId),
      body: {'upload_ids': uploadIds, 'utr': ?utr, 'note': ?note},
      action: action,
      integrity: true,
    );
    return response.object.optStr('message') ?? '';
  }

  Future<List<RefundCase>> refunds() async {
    final json = (await _api.get(ApiPaths.refunds)).object;
    return [for (final item in json.list('items')) RefundCase.fromJson(item)];
  }

  Future<RefundCase> refund(String refundId) async =>
      RefundCase.fromJson((await _api.get(ApiPaths.refund(refundId))).data);

  Future<UploadTicket> refundUpload(
    String refundId, {
    required String fileName,
    required String contentType,
    required int sizeBytes,
    required IdempotentAction action,
  }) async {
    final response = await _api.send(
      'POST',
      ApiPaths.refundEvidenceUploads(refundId),
      body: {'content_type': contentType, 'file_name': fileName, 'size_bytes': sizeBytes},
      action: action,
      integrity: true,
    );
    return UploadTicket.fromJson(response.data);
  }

  Future<void> submitRefundEvidence(
    String refundId, {
    required List<String> uploadIds,
    String? utr,
    String? note,
    required IdempotentAction action,
  }) => _api.send(
    'POST',
    ApiPaths.refundEvidence(refundId),
    body: {'upload_ids': uploadIds, 'utr': ?utr, 'note': ?note},
    action: action,
    integrity: true,
  );
}
