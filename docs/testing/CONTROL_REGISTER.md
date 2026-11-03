# Control register (pre-Phase-12, owner task §5.1)

Generated on 2026-11-02 from the app sources by a script that finds every button-like control with a label (`StButton`, Material buttons, radio rows, the navigation bar, back/close buttons, icon buttons with a tooltip, and every Super Admin catalog action). Each control has a stable ID for this register.

* **Widget test names it**: an automated widget test in the same app refers to that exact label. It is evidence that the control is exercised, not proof of every state in §5.2.
* **Device**: `pending` until the owner's phone check (none was connected during this task). Nothing here is marked as passed on a device.
* A label in ⟨angle brackets⟩ is computed at run time; the expression is shown.
* Generic form fields inside the Super Admin catalog forms are covered by `catalog_test.dart` (every field a form sends is one the server accepts).

| ID | App | Screen file:line | Control | Widget test names it | Device |
|---|---|---|---|---|---|
| C-001 | Customer | `mobile/lib/app/shell.dart:12` | Home | yes | pending |
| C-002 | Customer | `mobile/lib/app/shell.dart:13` | Buy | yes | pending |
| C-003 | Customer | `mobile/lib/app/shell.dart:14` | Sell | yes | pending |
| C-004 | Customer | `mobile/lib/app/shell.dart:15` | Team | yes | pending |
| C-005 | Customer | `mobile/lib/app/shell.dart:16` | My | yes | pending |
| C-006 | Customer | `mobile/lib/design/components/feedback.dart:268` | Retry | yes | pending |
| C-007 | Customer | `mobile/lib/design/components/feedback.dart:284` | Try again | yes | pending |
| C-008 | Customer | `mobile/lib/design/components/overlays.dart:31` | ⟨cancelLabel⟩ | no | pending |
| C-009 | Customer | `mobile/lib/design/components/overlays.dart:35` | ⟨confirmLabel⟩ | no | pending |
| C-010 | Customer | `mobile/lib/design/components/payment.dart:342` | Replace | no | pending |
| C-011 | Customer | `mobile/lib/features/auth/presentation/legal_pages.dart:159` | I have read this | no | pending |
| C-012 | Customer | `mobile/lib/features/auth/presentation/legal_pages.dart:144` | Back | yes | pending |
| C-013 | Customer | `mobile/lib/features/auth/presentation/session_pages.dart:137` | Try again | yes | pending |
| C-014 | Customer | `mobile/lib/features/auth/presentation/session_pages.dart:144` | Try again | yes | pending |
| C-015 | Customer | `mobile/lib/features/auth/presentation/session_pages.dart:176` | Try again | yes | pending |
| C-016 | Customer | `mobile/lib/features/auth/presentation/session_pages.dart:196` | Try again | yes | pending |
| C-017 | Customer | `mobile/lib/features/auth/presentation/session_pages.dart:239` | Continue | yes | pending |
| C-018 | Customer | `mobile/lib/features/auth/presentation/session_pages.dart:320` | Accept & Continue | yes | pending |
| C-019 | Customer | `mobile/lib/features/auth/presentation/sign_in_page.dart:130` | Send OTP | yes | pending |
| C-020 | Customer | `mobile/lib/features/auth/presentation/sign_in_page.dart:198` | Change number | no | pending |
| C-021 | Customer | `mobile/lib/features/auth/presentation/sign_in_page.dart:222` | Resend code | yes | pending |
| C-022 | Customer | `mobile/lib/features/auth/presentation/sign_in_page.dart:229` | Verify | yes | pending |
| C-023 | Customer | `mobile/lib/features/auth/presentation/sign_in_page.dart:302` | Continue | yes | pending |
| C-024 | Customer | `mobile/lib/features/auth/presentation/step_up_sheet.dart:185` | Send code | yes | pending |
| C-025 | Customer | `mobile/lib/features/auth/presentation/step_up_sheet.dart:200` | Send a new code | no | pending |
| C-026 | Customer | `mobile/lib/features/auth/presentation/step_up_sheet.dart:203` | Cancel | yes | pending |
| C-027 | Customer | `mobile/lib/features/buy/presentation/buy_confirmation_sheet.dart:182` | Continue to payment | yes | pending |
| C-028 | Customer | `mobile/lib/features/buy/presentation/buy_confirmation_sheet.dart:189` | ⟨_locked ? 'Close' : 'Cancel'⟩ | no | pending |
| C-029 | Customer | `mobile/lib/features/buy/presentation/buy_page.dart:91` | Review terms | yes | pending |
| C-030 | Customer | `mobile/lib/features/buy/presentation/buy_page.dart:126` | Listing capacity credit: not cash, not withdrawable, not usable at checkout. | no | pending |
| C-031 | Customer | `mobile/lib/features/buy/presentation/buy_page.dart:146` | Listing capacity credit: not cash, not withdrawable, not usable at checkout. | no | pending |
| C-032 | Customer | `mobile/lib/features/buy/presentation/product_detail_page.dart:135` | Back to Buy | yes | pending |
| C-033 | Customer | `mobile/lib/features/buy/presentation/product_detail_page.dart:148` | Back to Buy | yes | pending |
| C-034 | Customer | `mobile/lib/features/buy/presentation/product_detail_page.dart:285` | Report this product | yes | pending |
| C-035 | Customer | `mobile/lib/features/buy/presentation/product_detail_page.dart:358` | Retry | yes | pending |
| C-036 | Customer | `mobile/lib/features/buy/presentation/product_detail_page.dart:381` | See all reviews | yes | pending |
| C-037 | Customer | `mobile/lib/features/buy/presentation/product_detail_page.dart:443` | Buy now | yes | pending |
| C-038 | Customer | `mobile/lib/features/buy/presentation/product_detail_page.dart:479` | Review terms | yes | pending |
| C-039 | Customer | `mobile/lib/features/buy/presentation/product_detail_page.dart:108` | Back | yes | pending |
| C-040 | Customer | `mobile/lib/features/buy/presentation/report_sheet.dart:154` | Done | no | pending |
| C-041 | Customer | `mobile/lib/features/buy/presentation/report_sheet.dart:189` | Send report | yes | pending |
| C-042 | Customer | `mobile/lib/features/buy/presentation/report_sheet.dart:196` | Cancel | yes | pending |
| C-043 | Customer | `mobile/lib/features/buy/presentation/report_sheet.dart:168` | Listing capacity credit: not cash, not withdrawable, not usable at checkout. | no | pending |
| C-044 | Customer | `mobile/lib/features/buy/presentation/reviews_page.dart:38` | Back | yes | pending |
| C-045 | Customer | `mobile/lib/features/home/presentation/home_page.dart:154` | Retry | yes | pending |
| C-046 | Customer | `mobile/lib/features/home/presentation/home_page.dart:192` | Explore Buy | yes | pending |
| C-047 | Customer | `mobile/lib/features/maintenance/maintenance.dart:127` | Try again | yes | pending |
| C-048 | Customer | `mobile/lib/features/maintenance/maintenance.dart:128` | Open my orders | no | pending |
| C-049 | Customer | `mobile/lib/features/my/presentation/account_pages.dart:198` | ⟨session.current ? 'Log out of this device' : 'Sign out'⟩ | no | pending |
| C-050 | Customer | `mobile/lib/features/my/presentation/behaviour_page.dart:176` | Ask for help | yes | pending |
| C-051 | Customer | `mobile/lib/features/my/presentation/history_pages.dart:94` | Rate this product | yes | pending |
| C-052 | Customer | `mobile/lib/features/my/presentation/my_page.dart:136` | Details | no | pending |
| C-053 | Customer | `mobile/lib/features/my/presentation/my_page.dart:261` | Retry | yes | pending |
| C-054 | Customer | `mobile/lib/features/my/presentation/review_sheet.dart:131` | Post review | yes | pending |
| C-055 | Customer | `mobile/lib/features/my/presentation/review_sheet.dart:132` | Cancel | yes | pending |
| C-056 | Customer | `mobile/lib/features/orders/presentation/evidence_pages.dart:237` | Submit evidence | yes | pending |
| C-057 | Customer | `mobile/lib/features/orders/presentation/evidence_pages.dart:386` | Send evidence | no | pending |
| C-058 | Customer | `mobile/lib/features/orders/presentation/evidence_pages.dart:148` | Back | yes | pending |
| C-059 | Customer | `mobile/lib/features/orders/presentation/evidence_pages.dart:352` | Back | yes | pending |
| C-060 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:185` | I have paid | yes | pending |
| C-061 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:190` | Submit evidence | yes | pending |
| C-062 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:195` | Add evidence of the remaining payment | yes | pending |
| C-063 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:200` | Add evidence | yes | pending |
| C-064 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:205` | Open in Owned Things | yes | pending |
| C-065 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:298` | Ask for help | yes | pending |
| C-066 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:318` | Cancel order | yes | pending |
| C-067 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:328` | I paid. Ask for help | no | pending |
| C-068 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:336` | Contact support | no | pending |
| C-069 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:544` | Payment not received | yes | pending |
| C-070 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:560` | Ask for help | yes | pending |
| C-071 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:725` | Cancel order | yes | pending |
| C-072 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:733` | Keep order | no | pending |
| C-073 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:797` | Report payment not received | yes | pending |
| C-074 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:804` | Close | yes | pending |
| C-075 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:715` | ⟨entry.value⟩ | no | pending |
| C-076 | Customer | `mobile/lib/features/orders/presentation/order_page.dart:165` | Back | yes | pending |
| C-077 | Customer | `mobile/lib/features/orders/presentation/refund_pages.dart:278` | Submit refund evidence | no | pending |
| C-078 | Customer | `mobile/lib/features/orders/presentation/refund_pages.dart:90` | Back | yes | pending |
| C-079 | Customer | `mobile/lib/features/orders/presentation/refund_pages.dart:271` | Back | yes | pending |
| C-080 | Customer | `mobile/lib/features/owned/presentation/owned_pages.dart:294` | Try again | yes | pending |
| C-081 | Customer | `mobile/lib/features/owned/presentation/owned_pages.dart:453` | View listing | no | pending |
| C-082 | Customer | `mobile/lib/features/owned/presentation/owned_pages.dart:461` | Sell this item | yes | pending |
| C-083 | Customer | `mobile/lib/features/owned/presentation/owned_pages.dart:472` | Open | yes | pending |
| C-084 | Customer | `mobile/lib/features/owned/presentation/owned_pages.dart:487` | Get it on this device | no | pending |
| C-085 | Customer | `mobile/lib/features/owned/presentation/owned_pages.dart:511` | View certificate | no | pending |
| C-086 | Customer | `mobile/lib/features/sell/presentation/add_destination_page.dart:243` | Save | yes | pending |
| C-087 | Customer | `mobile/lib/features/sell/presentation/add_destination_page.dart:214` | Close | yes | pending |
| C-088 | Customer | `mobile/lib/features/sell/presentation/destinations_page.dart:143` | Add destination | yes | pending |
| C-089 | Customer | `mobile/lib/features/sell/presentation/destinations_page.dart:161` | Add destination | yes | pending |
| C-090 | Customer | `mobile/lib/features/sell/presentation/destinations_page.dart:240` | Reactivate | yes | pending |
| C-091 | Customer | `mobile/lib/features/sell/presentation/destinations_page.dart:246` | Remove | yes | pending |
| C-092 | Customer | `mobile/lib/features/sell/presentation/destinations_page.dart:110` | Back | yes | pending |
| C-093 | Customer | `mobile/lib/features/sell/presentation/listing_wizard_page.dart:327` | ⟨label⟩ | no | pending |
| C-094 | Customer | `mobile/lib/features/sell/presentation/listing_wizard_page.dart:333` | View listing | no | pending |
| C-095 | Customer | `mobile/lib/features/sell/presentation/listing_wizard_page.dart:489` | Add destination | yes | pending |
| C-096 | Customer | `mobile/lib/features/sell/presentation/listing_wizard_page.dart:295` | Close | yes | pending |
| C-097 | Customer | `mobile/lib/features/sell/presentation/my_listings_page.dart:82` | Start a new listing | yes | pending |
| C-098 | Customer | `mobile/lib/features/sell/presentation/my_listings_page.dart:350` | Publish | yes | pending |
| C-099 | Customer | `mobile/lib/features/sell/presentation/my_listings_page.dart:354` | Edit details | yes | pending |
| C-100 | Customer | `mobile/lib/features/sell/presentation/my_listings_page.dart:363` | Payment destinations | yes | pending |
| C-101 | Customer | `mobile/lib/features/sell/presentation/my_listings_page.dart:371` | Cancel listing | yes | pending |
| C-102 | Customer | `mobile/lib/features/sell/presentation/my_listings_page.dart:496` | Save | yes | pending |
| C-103 | Customer | `mobile/lib/features/sell/presentation/my_listings_page.dart:498` | Cancel | yes | pending |
| C-104 | Customer | `mobile/lib/features/sell/presentation/my_listings_page.dart:594` | Save | yes | pending |
| C-105 | Customer | `mobile/lib/features/sell/presentation/my_listings_page.dart:601` | Cancel | yes | pending |
| C-106 | Customer | `mobile/lib/features/sell/presentation/my_listings_page.dart:55` | Back | yes | pending |
| C-107 | Customer | `mobile/lib/features/sell/presentation/my_listings_page.dart:252` | Back | yes | pending |
| C-108 | Customer | `mobile/lib/features/sell/presentation/my_products_page.dart:68` | Start a new listing | yes | pending |
| C-109 | Customer | `mobile/lib/features/sell/presentation/my_products_page.dart:41` | Back | yes | pending |
| C-110 | Customer | `mobile/lib/features/sell/presentation/product_wizard_page.dart:628` | ⟨label⟩ | no | pending |
| C-111 | Customer | `mobile/lib/features/sell/presentation/product_wizard_page.dart:648` | Done | no | pending |
| C-112 | Customer | `mobile/lib/features/sell/presentation/product_wizard_page.dart:717` | Add tag | yes | pending |
| C-113 | Customer | `mobile/lib/features/sell/presentation/product_wizard_page.dart:763` | Check again | no | pending |
| C-114 | Customer | `mobile/lib/features/sell/presentation/product_wizard_page.dart:779` | Retry | yes | pending |
| C-115 | Customer | `mobile/lib/features/sell/presentation/product_wizard_page.dart:829` | My products | yes | pending |
| C-116 | Customer | `mobile/lib/features/sell/presentation/product_wizard_page.dart:976` | Create listing | yes | pending |
| C-117 | Customer | `mobile/lib/features/sell/presentation/product_wizard_page.dart:981` | Back | yes | pending |
| C-118 | Customer | `mobile/lib/features/sell/presentation/product_wizard_page.dart:842` | ⟨options.$1⟩ | no | pending |
| C-119 | Customer | `mobile/lib/features/sell/presentation/product_wizard_page.dart:843` | ⟨options.$2⟩ | no | pending |
| C-120 | Customer | `mobile/lib/features/sell/presentation/product_wizard_page.dart:922` | Listing capacity credit: not cash, not withdrawable, not usable at checkout. | no | pending |
| C-121 | Customer | `mobile/lib/features/sell/presentation/product_wizard_page.dart:584` | Close | yes | pending |
| C-122 | Customer | `mobile/lib/features/sell/presentation/product_wizard_page.dart:958` | Back | yes | pending |
| C-123 | Customer | `mobile/lib/features/sell/presentation/sell_hub_page.dart:75` | Start a new listing | yes | pending |
| C-124 | Customer | `mobile/lib/features/sell/presentation/sell_hub_page.dart:117` | How selling works | yes | pending |
| C-125 | Customer | `mobile/lib/features/sell/presentation/sell_hub_page.dart:188` | Close | yes | pending |
| C-126 | Customer | `mobile/lib/features/sell/presentation/sell_widgets.dart:93` | Review terms | yes | pending |
| C-127 | Customer | `mobile/lib/features/sell/presentation/sell_widgets.dart:138` | Back | yes | pending |
| C-128 | Customer | `mobile/lib/features/sell/presentation/sell_widgets.dart:261` | Cancel upload | no | pending |
| C-129 | Customer | `mobile/lib/features/sell/presentation/sell_widgets.dart:263` | Try again | yes | pending |
| C-130 | Customer | `mobile/lib/features/sell/presentation/sell_widgets.dart:268` | ⟨state == EvidenceState.ready ? 'Replace file' : 'Choose another file'⟩ | no | pending |
| C-131 | Customer | `mobile/lib/features/sell/presentation/sell_widgets.dart:399` | Retry | yes | pending |
| C-132 | Customer | `mobile/lib/features/sell/presentation/sell_widgets.dart:405` | Explain the rule | yes | pending |
| C-133 | Customer | `mobile/lib/features/sell/presentation/sell_widgets.dart:415` | Close | yes | pending |
| C-134 | Customer | `mobile/lib/features/sell/presentation/sell_widgets.dart:150` | Close | yes | pending |
| C-135 | Customer | `mobile/lib/features/shared/record_list.dart:65` | Back | yes | pending |
| C-136 | Customer | `mobile/lib/features/shared/screen_parts.dart:157` | Retry | yes | pending |
| C-137 | Customer | `mobile/lib/features/support/presentation/customer_care_pages.dart:109` | New ticket | yes | pending |
| C-138 | Customer | `mobile/lib/features/support/presentation/customer_care_pages.dart:358` | Send | yes | pending |
| C-139 | Customer | `mobile/lib/features/support/presentation/customer_care_pages.dart:413` | Remove file | no | pending |
| C-140 | Customer | `mobile/lib/features/support/presentation/customer_care_pages.dart:421` | Add a file | no | pending |
| C-141 | Customer | `mobile/lib/features/support/presentation/customer_care_pages.dart:913` | Try again | yes | pending |
| C-142 | Customer | `mobile/lib/features/support/presentation/customer_care_pages.dart:914` | Remove file | no | pending |
| C-143 | Customer | `mobile/lib/features/support/presentation/customer_care_pages.dart:928` | New ticket | yes | pending |
| C-144 | Customer | `mobile/lib/features/support/presentation/customer_care_pages.dart:300` | Close | yes | pending |
| C-145 | Customer | `mobile/lib/features/support/presentation/customer_care_pages.dart:615` | Back | yes | pending |
| C-146 | Customer | `mobile/lib/features/team/presentation/team_page.dart:228` | Share link | yes | pending |
| C-147 | Customer | `mobile/lib/features/team/presentation/team_page.dart:241` | Copy invite link | yes | pending |
| S-001 | Super Admin | `super-admin-mobile/lib/design/widgets.dart:705` | Try again | yes | pending |
| S-002 | Super Admin | `super-admin-mobile/lib/features/app.dart:169` | Try again | yes | pending |
| S-003 | Super Admin | `super-admin-mobile/lib/features/app.dart:364` | Verify | yes | pending |
| S-004 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:233` | Decide payment | yes | pending |
| S-005 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:246` | Request more evidence | no | pending |
| S-006 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:282` | Open review (a party asked) | yes | pending |
| S-007 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:291` | Run verification again | no | pending |
| S-008 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:299` | Cancel order | no | pending |
| S-009 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:315` | Mark false UTR (buyer) | no | pending |
| S-010 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:360` | Freeze, unfreeze, block or unblock | no | pending |
| S-011 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:419` | Open a case from the buyer\ | no | pending |
| S-012 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:429` | Settle a refund obligation | no | pending |
| S-013 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:437` | Reverse an obligation entry | no | pending |
| S-014 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:454` | Hold seller-side amount | no | pending |
| S-015 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:461` | Release hold | no | pending |
| S-016 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:467` | Instruct the seller to refund | no | pending |
| S-017 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:480` | Verify the seller\ | no | pending |
| S-018 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:491` | Complete with reversals | yes | pending |
| S-019 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:505` | Record seller default | no | pending |
| S-020 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:514` | Reject the case | no | pending |
| S-021 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:625` | Reveal the full phone number (audited) | no | pending |
| S-022 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:631` | Rename username | no | pending |
| S-023 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:636` | Block this phone | no | pending |
| S-024 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:645` | Lift the phone block | no | pending |
| S-025 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:704` | Restore points (first time exactly +0.5) | no | pending |
| S-026 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:715` | Keep restricted | no | pending |
| S-027 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:743` | Set the exact penalty | no | pending |
| S-028 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:749` | No penalty | no | pending |
| S-029 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:750` | Settle a penalty | no | pending |
| S-030 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:756` | Reverse a penalty entry | no | pending |
| S-031 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:790` | Decide a case | no | pending |
| S-032 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:840` | Decide | yes | pending |
| S-033 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:870` | Act on a report case | no | pending |
| S-034 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:907` | Hide a review | yes | pending |
| S-035 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:925` | Unhide a review | yes | pending |
| S-036 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:961` | Decide a listing review | no | pending |
| S-037 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1001` | Reply | no | pending |
| S-038 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1014` | Edit my reply | no | pending |
| S-039 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1023` | Set status | no | pending |
| S-040 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1037` | Set priority | no | pending |
| S-041 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1076` | Send a targeted alert | no | pending |
| S-042 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1081` | Revise an alert | no | pending |
| S-043 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1082` | Send a broadcast | no | pending |
| S-044 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1120` | Record an adjustment | no | pending |
| S-045 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1131` | Hide from admin views | no | pending |
| S-046 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1139` | Unhide | yes | pending |
| S-047 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1170` | Apply a private override | no | pending |
| S-048 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1180` | Hide, unhide, revoke or reinstate | no | pending |
| S-049 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1215` | Publish a new global rate | no | pending |
| S-050 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1228` | Create an override | no | pending |
| S-051 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1243` | Revoke an override | no | pending |
| S-052 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1280` | Invite an ADMIN | no | pending |
| S-053 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1291` | Revoke an invitation | no | pending |
| S-054 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1307` | Approve | no | pending |
| S-055 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1316` | Suspend | no | pending |
| S-056 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1325` | Restore | no | pending |
| S-057 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1333` | Record a delegation | no | pending |
| S-058 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1375` | Switch maintenance | no | pending |
| S-059 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1385` | Set a feature flag | no | pending |
| S-060 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1396` | Set the capacity model | no | pending |
| S-061 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1444` | Change password | yes | pending |
| S-062 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1451` | Revoke this device | no | pending |
| S-063 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1459` | Cancel this recovery | no | pending |
| S-064 | Super Admin | `super-admin-mobile/lib/features/catalog.dart:1467` | Sign out every session | no | pending |
| S-065 | Super Admin | `super-admin-mobile/lib/features/control_pages.dart:399` | Look up | yes | pending |
| S-066 | Super Admin | `super-admin-mobile/lib/features/control_pages.dart:458` | Review adjustment | yes | pending |
| S-067 | Super Admin | `super-admin-mobile/lib/features/control_pages.dart:672` | Check chain integrity | yes | pending |
| S-068 | Super Admin | `super-admin-mobile/lib/features/flow_steps.dart:135` | Send code | yes | pending |
| S-069 | Super Admin | `super-admin-mobile/lib/features/flow_steps.dart:144` | Verify | yes | pending |
| S-070 | Super Admin | `super-admin-mobile/lib/features/flow_steps.dart:160` | Continue with Google | yes | pending |
| S-071 | Super Admin | `super-admin-mobile/lib/features/generic_pages.dart:239` | ⟨label⟩ | no | pending |
| S-072 | Super Admin | `super-admin-mobile/lib/features/generic_pages.dart:572` | Search | no | pending |
| S-073 | Super Admin | `super-admin-mobile/lib/features/generic_pages.dart:1011` | Submit | yes | pending |
| S-074 | Super Admin | `super-admin-mobile/lib/features/generic_pages.dart:949` | Pick a date and time | no | pending |
| S-075 | Super Admin | `super-admin-mobile/lib/features/record_pages.dart:522` | Edit reply | no | pending |
| S-076 | Super Admin | `super-admin-mobile/lib/features/record_pages.dart:621` | Send reply | yes | pending |
| S-077 | Super Admin | `super-admin-mobile/lib/features/recovery_page.dart:229` | Finish recovery | yes | pending |
| S-078 | Super Admin | `super-admin-mobile/lib/features/recovery_page.dart:246` | Continue | yes | pending |
| S-079 | Super Admin | `super-admin-mobile/lib/features/recovery_page.dart:276` | Request recovery | no | pending |
| S-080 | Super Admin | `super-admin-mobile/lib/features/shell.dart:160` | Open navigation | yes | pending |
| S-081 | Super Admin | `super-admin-mobile/lib/features/shell.dart:202` | ⟨compact ? 'Expand navigation' : 'Collapse navigation'⟩ | no | pending |
| S-082 | Super Admin | `super-admin-mobile/lib/features/sign_in_page.dart:140` | Continue | yes | pending |
| S-083 | Super Admin | `super-admin-mobile/lib/features/sign_in_page.dart:151` | Sign in | yes | pending |

Controls: 230 (customer 147, Super Admin 83); named by a widget test: 135.
