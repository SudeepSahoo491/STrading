/**
 * Routes of the admin web. Every page except the sign-in, bootstrap, invitation and recovery
 * flows needs a signed-in staff session, and each page also needs its capability; the server
 * checks both again on every request, so these guards only decide what is shown.
 */

import type { ReactNode } from "react";
import { createBrowserRouter, Outlet, RouterProvider } from "react-router";

import { SessionProvider } from "./auth/session";
import { Layout, RequireCapability, RequireSession } from "./components/ui";
import {
  AccountPage,
  AuditPage,
  CapacityPage,
  ConfigPage,
  HealthPage,
  RewardsPage,
  StaffPage,
} from "./pages/control";
import { BootstrapPage, InvitationPage, LoginPage, RecoveryPage } from "./pages/flows";
import {
  BehaviourPage,
  DashboardPage,
  FraudPage,
  MessagesPage,
  ModerationPage,
  OrderPage,
  OrdersPage,
  PenaltiesPage,
  ReferralAccountabilityPage,
  RefundPage,
  RefundsPage,
  ReportsPage,
  ReviewCasePage,
  ReviewsPage,
  SupportPage,
  TicketPage,
  UserPage,
  UsersPage,
  VerificationPage,
} from "./pages/queues";

function guarded(capability: string, page: ReactNode) {
  return <RequireCapability capability={capability}>{page}</RequireCapability>;
}

function Shell() {
  return (
    <RequireSession>
      <Layout>
        <Outlet />
      </Layout>
    </RequireSession>
  );
}

export const routes = [
  { path: "/login", element: <LoginPage /> },
  { path: "/bootstrap", element: <BootstrapPage /> },
  { path: "/invitation", element: <InvitationPage /> },
  { path: "/recovery", element: <RecoveryPage /> },
  {
    element: <Shell />,
    children: [
      { path: "/", element: guarded("dashboard.read", <DashboardPage />) },
      { path: "/verification", element: guarded("payments.read", <VerificationPage />) },
      { path: "/verification/:caseId", element: guarded("payments.read", <ReviewCasePage />) },
      { path: "/orders", element: guarded("orders.read", <OrdersPage />) },
      { path: "/orders/:orderId", element: guarded("orders.read", <OrderPage />) },
      { path: "/refunds", element: guarded("refunds.read", <RefundsPage />) },
      { path: "/refunds/:refundId", element: guarded("refunds.read", <RefundPage />) },
      { path: "/penalties", element: guarded("penalties.manage", <PenaltiesPage />) },
      { path: "/moderation", element: guarded("products.read", <ModerationPage />) },
      { path: "/reports", element: guarded("reports.manage", <ReportsPage />) },
      { path: "/reviews", element: guarded("reviews.manage", <ReviewsPage />) },
      { path: "/fraud", element: guarded("fraud.read", <FraudPage />) },
      { path: "/behaviour", element: guarded("behaviour.read", <BehaviourPage />) },
      { path: "/referrals", element: guarded("referrals.read", <ReferralAccountabilityPage />) },
      { path: "/support", element: guarded("support.read", <SupportPage />) },
      { path: "/support/:ticketId", element: guarded("support.read", <TicketPage />) },
      { path: "/messages", element: guarded("notifications.manage", <MessagesPage />) },
      { path: "/users", element: guarded("users.read", <UsersPage />) },
      { path: "/users/:userId", element: guarded("users.read", <UserPage />) },
      { path: "/capacity", element: guarded("adjustments.read", <CapacityPage />) },
      { path: "/rewards", element: guarded("rewards.read", <RewardsPage />) },
      { path: "/staff", element: guarded("staff.read", <StaffPage />) },
      { path: "/audit", element: guarded("audit.read", <AuditPage />) },
      { path: "/config", element: guarded("config.read", <ConfigPage />) },
      { path: "/health", element: guarded("system.read", <HealthPage />) },
      { path: "/account", element: <AccountPage /> },
    ],
  },
];

export function App() {
  return (
    <SessionProvider>
      <RouterProvider router={createBrowserRouter(routes)} />
    </SessionProvider>
  );
}
