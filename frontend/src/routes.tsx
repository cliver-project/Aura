import { Navigate, type RouteObject } from "react-router-dom";

import { userRoutes, type AuthedNavItem } from "cliver-playbook-app-user";

import { AgentsPage } from "@/pages/AgentsPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { ExportsPage } from "@/pages/ExportsPage";
import { HarnessBuilderPage } from "@/pages/HarnessBuilderPage";
import { HarnessDetailPage } from "@/pages/HarnessDetailPage";
import { McpServersPage } from "@/pages/McpServersPage";
import { PipelinesPage } from "@/pages/PipelinesPage";
import { ProjectDetailPage } from "@/pages/ProjectDetailPage";
import { ProjectsPage } from "@/pages/ProjectsPage";
import { RequirementDetailPage } from "@/pages/RequirementDetailPage";
import { RunsPage } from "@/pages/RunsPage";
import { SettingsPage } from "@/pages/SettingsPage";
import { SkillsPage } from "@/pages/SkillsPage";

/**
 * Aura's routes and header entries, contributed to the composed shell.
 *
 * Route paths are relative (children of the layout route); nav targets are
 * absolute. The index route is Aura's dashboard; the basic package's demo
 * items page stays reachable at /items.
 *
 * The user package's admin settings page is remapped to /admin-settings so
 * Aura's settings page owns /settings. The remap copies the route objects;
 * the package is never edited.
 */
export const projectRoutes: RouteObject[] = [
  { index: true, element: <DashboardPage /> },
  { path: "projects", element: <ProjectsPage /> },
  { path: "projects/:projectId", element: <ProjectDetailPage /> },
  { path: "requirements/:requirementId", element: <RequirementDetailPage /> },
  { path: "agents", element: <AgentsPage /> },
  { path: "skills", element: <SkillsPage /> },
  { path: "pipelines", element: <PipelinesPage /> },
  { path: "harness", element: <ExportsPage /> },
  { path: "harness/new", element: <HarnessBuilderPage /> },
  { path: "harness/:name", element: <HarnessDetailPage /> },
  { path: "harness/:name/edit", element: <HarnessBuilderPage /> },
  { path: "exports", element: <Navigate to="/harness" replace /> },
  { path: "mcp", element: <McpServersPage /> },
  { path: "runs", element: <RunsPage /> },
  { path: "settings", element: <SettingsPage /> },
];

export const adminSettingsRoutes: RouteObject[] = userRoutes.map((route) =>
  route.path === "settings" ? { ...route, path: "admin-settings" } : route,
);

export const userRoutesWithoutSettings: RouteObject[] = userRoutes.filter(
  (route) => route.path !== "settings",
);

export const projectNavItems: AuthedNavItem[] = [
  { to: "/", labelKey: "nav.dashboard", perm: null, end: true },
  { to: "/projects", labelKey: "nav.projects", perm: null },
  { to: "/agents", labelKey: "nav.agents", perm: null },
  { to: "/skills", labelKey: "nav.skills", perm: null },
  { to: "/pipelines", labelKey: "nav.pipelines", perm: null },
  { to: "/harness", labelKey: "nav.exports", perm: null },
  { to: "/mcp", labelKey: "nav.mcp", perm: null },
  { to: "/runs", labelKey: "nav.runs", perm: null },
  { to: "/admin-settings", labelKey: "nav.adminSettings", perm: "settings:read" },
  { to: "/settings", labelKey: "nav.settings", perm: null },
];
