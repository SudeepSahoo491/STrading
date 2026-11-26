/// Consumer API paths the app may call. Every entry must exist in the committed
/// contract `backend/openapi/api-v1.json` (checked by test/contract), and no admin
/// path may ever appear: the admin API is a separate service the consumer app never
/// reaches (PDF §61; D-013).
///
/// Paths are added by the feature phase that first uses them. Templated paths keep the
/// contract's `{name}` form; the builders below fill them only with a well-formed
/// public ID, so no other text can reach the path.
library;

abstract final class ApiPaths {
  static const String authStart = '/v1/auth/start';
  static const String authVerify = '/v1/auth/verify';
  static const String authRegister = '/v1/auth/register';
  static const String authRefresh = '/v1/auth/refresh';
  static const String authLogout = '/v1/auth/logout';
  // D-139: hardware device key enrolment (before any session; no proof, no integrity token).
  static const String deviceChallenge = '/v1/device/challenge';
  static const String deviceRegister = '/v1/device/register';
  static const String me = '/v1/me';

  // HOME (UI_SPEC §4; screen spec §3).
  static const String rewardsSummary = '/v1/rewards/summary';
  static const String orders = '/v1/orders';
  static const String myListings = '/v1/listings/my';

  // BUY (UI_SPEC §5; screen spec §4).
  static const String listings = '/v1/listings';
  static const String listingDetail = '/v1/listings/{listing_id}';
  static const String productReviews = '/v1/products/{product_id}/reviews';
  static const String productReport = '/v1/products/{product_id}/report';

  // SELL (UI_SPEC §7; screen spec §6).
  static const String authStepUp = '/v1/auth/step-up';
  static const String products = '/v1/products';
  static const String myProducts = '/v1/me/products';
  static const String productDetail = '/v1/products/{product_id}';
  static const String productVersions = '/v1/products/{product_id}/versions';
  static const String productRights = '/v1/products/{product_id}/rights';
  static const String rightsDeclaration = '/v1/products/{product_id}/rights-declaration';
  static const String rightsEvidence = '/v1/products/{product_id}/rights-evidence';
  static const String productSubmit = '/v1/products/{product_id}/submit';
  static const String productDelete = '/v1/products/{product_id}/delete';
  static const String uploads = '/v1/uploads';
  static const String declarationPolicy = '/v1/rights-declarations/current';
  static const String listingLimit = '/v1/listings/resale-preview';
  static const String listingPublish = '/v1/listings/{listing_id}/publish';
  static const String listingCancel = '/v1/listings/{listing_id}/cancel';
  static const String listingDestinations = '/v1/listings/{listing_id}/payment-destinations';
  static const String paymentDestinations = '/v1/payment-destinations';
  static const String destinationQrUploads = '/v1/payment-destinations/qr-uploads';
  static const String paymentDestination = '/v1/payment-destinations/{destination_id}';
  static const String destinationReactivate = '/v1/payment-destinations/{destination_id}/reactivate';

  // TEAM (UI_SPEC §8; screen spec §7).
  static const String team = '/v1/team';
  static const String referralLevelA = '/v1/referral/level-a';
  static const String referralLevelB = '/v1/referral/level-b';
  static const String referralCommissions = '/v1/referral/commission-history';
  static const String referralMilestones = '/v1/referral/milestones';
  static const String referralMilestoneClaim = '/v1/referral/milestones/{code}/claim';

  // The promotional bonus the user claims over Home (owner D-124).
  static const String promotionBonus = '/v1/promotions/bonus';
  static const String promotionBonusClaim = '/v1/promotions/bonus/claim';

  // MY (UI_SPEC §9; screen spec §8).
  static const String rewardsHistory = '/v1/rewards/history';
  static const String behaviourSummary = '/v1/behaviour/summary';
  static const String behaviourHistory = '/v1/behaviour/history';
  static const String behaviourHelpRequest = '/v1/behaviour/help-request';
  static const String balanceRecord = '/v1/balance-record';
  static const String authSessions = '/v1/auth/sessions';
  static const String authSession = '/v1/auth/sessions/{session_id}';

  /// The order: its instruction, evidence status and next action.
  static const String orderDetail = '/v1/orders/{order_id}';

  // Owned Things (UI_SPEC §9; screen spec §8.4–§8.7; D-071 as amended by D-099).
  static const String ownedItems = '/v1/owned-items';
  static const String ownedItem = '/v1/owned-items/{license_id}';
  static const String ownedOpenSession = '/v1/owned-items/{license_id}/open-session';
  static const String ownedSyncAccess = '/v1/owned-items/{license_id}/sync-access';
  static const String ownedDeliveryReceipt = '/v1/owned-items/{license_id}/delivery-receipt';
  static const String contentFile = '/v1/content-sessions/{session_id}/files/{index}';
  static const String licenceDetail = '/v1/licenses/{license_id}';
  static const String licenceCertificate = '/v1/licenses/{license_id}/certificate';
  static const String certificateDocument = '/v1/certificate-grants/{grant_id}/document';

  // Customer Care (UI_SPEC §9 "Customer Care"; screen spec §8.14; D-078).
  static const String supportTickets = '/v1/support/tickets';
  static const String supportTicket = '/v1/support/tickets/{ticket_id}';
  static const String supportTicketMessages = '/v1/support/tickets/{ticket_id}/messages';
  static const String supportAttachmentUploads = '/v1/support/attachment-uploads';
  static const String supportReplyStatus = '/v1/support/replies/unread';
  static const String supportRepliesRead = '/v1/support/tickets/{ticket_id}/replies/read';
  // D-155: the Telegram link and the tutorial videos.
  static const String supportHelpResources = '/v1/support/help-resources';

  // Checkout and orders (UI_SPEC §6; screen spec §5).
  static const String orderEvidenceUploadsPath = '/v1/orders/{order_id}/evidence-uploads';
  static const String orderBuyerEvidencePath = '/v1/orders/{order_id}/buyer-payment-evidence';
  static const String orderSellerEvidencePath = '/v1/orders/{order_id}/seller-payment-evidence';
  static const String orderNotReceivedPath = '/v1/orders/{order_id}/payment-not-received';
  static const String orderCancelPath = '/v1/orders/{order_id}/cancel';
  static const String orderHelpPath = '/v1/orders/{order_id}/verification/request';
  static const String reviewUploadsPath = '/v1/payment-review-cases/{case_id}/evidence-uploads';
  static const String reviewEvidencePath = '/v1/payment-review-cases/{case_id}/additional-evidence';

  // Refunds (UI_SPEC §9; screen spec §8.15).
  static const String refunds = '/v1/refunds';
  static const String refundDetail = '/v1/refunds/{refund_id}';
  static const String refundUploadsPath = '/v1/refunds/{refund_id}/evidence-uploads';
  static const String refundEvidencePath = '/v1/refunds/{refund_id}/evidence';

  // Terms and Privacy Policy (D-109).
  static const String consents = '/v1/consents';
  static const String legalDocumentPath = '/v1/legal-documents/{document_type}';

  // Message Box (UI_SPEC §11; screen spec §2.2; D-078).
  static const String notifications = '/v1/notifications';
  static const String notificationReadPath = '/v1/notifications/{notification_id}/read';

  static const List<String> all = [
    authStart,
    authVerify,
    authRegister,
    authRefresh,
    authLogout,
    me,
    rewardsSummary,
    orders,
    myListings,
    listings,
    listingDetail,
    productReviews,
    productReport,
    authStepUp,
    products,
    myProducts,
    productDetail,
    productVersions,
    productRights,
    rightsDeclaration,
    rightsEvidence,
    productSubmit,
    uploads,
    declarationPolicy,
    listingLimit,
    listingPublish,
    listingCancel,
    listingDestinations,
    paymentDestinations,
    destinationQrUploads,
    paymentDestination,
    destinationReactivate,
    team,
    referralLevelA,
    referralLevelB,
    referralCommissions,
    referralMilestones,
    referralMilestoneClaim,
    promotionBonus,
    promotionBonusClaim,
    rewardsHistory,
    behaviourSummary,
    behaviourHistory,
    behaviourHelpRequest,
    balanceRecord,
    authSessions,
    authSession,
    orderDetail,
    ownedItems,
    ownedItem,
    ownedOpenSession,
    ownedSyncAccess,
    ownedDeliveryReceipt,
    contentFile,
    licenceDetail,
    licenceCertificate,
    certificateDocument,
    supportTickets,
    supportTicket,
    supportTicketMessages,
    supportAttachmentUploads,
    supportReplyStatus,
    supportRepliesRead,
    supportHelpResources,
    notifications,
    notificationReadPath,
    orderEvidenceUploadsPath,
    orderBuyerEvidencePath,
    orderSellerEvidencePath,
    orderNotReceivedPath,
    orderCancelPath,
    orderHelpPath,
    reviewUploadsPath,
    reviewEvidencePath,
    refunds,
    refundDetail,
    refundUploadsPath,
    refundEvidencePath,
    consents,
    legalDocumentPath,
  ];

  /// The backend's public ID format (`LST-…`, `PRD-…`), as in `OrderCreateIn`.
  static final RegExp publicId = RegExp(r'^[A-Za-z]{3,4}-[0-9A-Za-z]{12}$');

  static String listing(String listingId) => _fill(listingDetail, 'listing_id', listingId);

  static String reviews(String productId) => _fill(productReviews, 'product_id', productId);

  static String report(String productId) => _fill(productReport, 'product_id', productId);

  static String product(String productId) => _fill(productDetail, 'product_id', productId);

  static String versions(String productId) => _fill(productVersions, 'product_id', productId);

  static String rights(String productId) => _fill(productRights, 'product_id', productId);

  static String declaration(String productId) => _fill(rightsDeclaration, 'product_id', productId);

  static String evidence(String productId) => _fill(rightsEvidence, 'product_id', productId);

  static String submit(String productId) => _fill(productSubmit, 'product_id', productId);
  static String deleteProduct(String productId) => _fill(productDelete, 'product_id', productId);

  static String publish(String listingId) => _fill(listingPublish, 'listing_id', listingId);

  static String cancel(String listingId) => _fill(listingCancel, 'listing_id', listingId);

  static String destinationsOf(String listingId) => _fill(listingDestinations, 'listing_id', listingId);

  static String destination(String destinationId) => _fill(paymentDestination, 'destination_id', destinationId);

  static String reactivate(String destinationId) => _fill(destinationReactivate, 'destination_id', destinationId);

  static String session(String sessionId) => _fill(authSession, 'session_id', sessionId);

  static String order(String orderId) => _fill(orderDetail, 'order_id', orderId);

  static String orderEvidenceUploads(String orderId) => _fill(orderEvidenceUploadsPath, 'order_id', orderId);

  static String orderBuyerEvidence(String orderId) => _fill(orderBuyerEvidencePath, 'order_id', orderId);

  static String orderSellerEvidence(String orderId) => _fill(orderSellerEvidencePath, 'order_id', orderId);

  static String orderPaymentNotReceived(String orderId) => _fill(orderNotReceivedPath, 'order_id', orderId);

  static String orderCancel(String orderId) => _fill(orderCancelPath, 'order_id', orderId);

  static String orderHelp(String orderId) => _fill(orderHelpPath, 'order_id', orderId);

  static String reviewEvidenceUploads(String caseId) => _fill(reviewUploadsPath, 'case_id', caseId);

  static String reviewAdditionalEvidence(String caseId) => _fill(reviewEvidencePath, 'case_id', caseId);

  static String refund(String refundId) => _fill(refundDetail, 'refund_id', refundId);

  static String refundEvidenceUploads(String refundId) => _fill(refundUploadsPath, 'refund_id', refundId);

  static String refundEvidence(String refundId) => _fill(refundEvidencePath, 'refund_id', refundId);

  /// `TERMS` or `PRIVACY`.
  static String legalDocument(String documentType) {
    if (!RegExp(r'^[A-Z_]{1,32}$').hasMatch(documentType)) {
      throw ArgumentError.value(documentType, 'document_type', 'is not a document type');
    }
    return legalDocumentPath.replaceFirst('{document_type}', documentType);
  }

  /// A milestone box code, as the contract's path pattern allows.
  static final RegExp milestoneCode = RegExp(r'^[A-Za-z]{1,4}$');

  static String milestoneClaim(String code) {
    if (!milestoneCode.hasMatch(code)) throw ArgumentError.value(code, 'code', 'is not a milestone code');
    return referralMilestoneClaim.replaceFirst('{code}', code);
  }

  static String owned(String licenceId) => _fill(ownedItem, 'license_id', licenceId);

  static String openSession(String licenceId) => _fill(ownedOpenSession, 'license_id', licenceId);

  static String syncAccess(String licenceId) => _fill(ownedSyncAccess, 'license_id', licenceId);

  static String deliveryReceipt(String licenceId) => _fill(ownedDeliveryReceipt, 'license_id', licenceId);

  static String licence(String licenceId) => _fill(licenceDetail, 'license_id', licenceId);

  static String certificate(String licenceId) => _fill(licenceCertificate, 'license_id', licenceId);

  static String ticket(String ticketId) => _fill(supportTicket, 'ticket_id', ticketId);

  static String ticketMessages(String ticketId) => _fill(supportTicketMessages, 'ticket_id', ticketId);

  static String ticketRepliesRead(String ticketId) => _fill(supportRepliesRead, 'ticket_id', ticketId);

  static String notificationRead(String notificationId) =>
      _fill(notificationReadPath, 'notification_id', notificationId);

  static final RegExp _contentFile = RegExp(
    r'^/v1/content-sessions/([A-Za-z]{3,4}-[0-9A-Za-z]{12})/files/([1-9][0-9]{0,3})$',
  );
  static final RegExp _certificateDocument = RegExp(
    r'^/v1/certificate-grants/([A-Za-z]{3,4}-[0-9A-Za-z]{12})/document$',
  );

  /// A server-supplied content URL, accepted only in its exact contract form (no host, no
  /// query, no other path).
  static String contentFileUrl(String serverPath) {
    if (!_contentFile.hasMatch(serverPath)) throw ArgumentError.value(serverPath, 'content_url', 'unexpected form');
    return serverPath;
  }

  /// A server-supplied certificate document URL, accepted only in its exact contract form.
  static String certificateDocumentUrl(String serverPath) {
    if (!_certificateDocument.hasMatch(serverPath)) {
      throw ArgumentError.value(serverPath, 'certificate_url', 'unexpected form');
    }
    return serverPath;
  }

  static String _fill(String template, String name, String id) {
    if (!publicId.hasMatch(id)) throw ArgumentError.value(id, name, 'is not a public ID');
    return template.replaceFirst('{$name}', id);
  }

  /// True for a path the consumer client is allowed to call.
  static bool isConsumerPath(String path) =>
      path.startsWith('/v1/') && !path.startsWith('/v1/admin') && !path.contains('..');
}
