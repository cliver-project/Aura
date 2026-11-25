import { useQuery, useQueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { BrowserRouter, Navigate, useRoutes, type RouteObject } from "react-router-dom";
import { Toaster } from "sonner";

import { api } from "@/api/client";
import type { OnboardingStatus } from "@/api/types";
import { Button } from "@/components/ui/button";
import {
  adminSettingsRoutes,
  projectNavItems,
  projectRoutes,
  userRoutesWithoutSettings,
} from "@/routes";

import { ThemeProvider, basicRoutes, queryClient } from "cliver-playbook-app-basic";
import { ragNavItems, ragRoutes, ragStandaloneRoutes } from "cliver-playbook-app-rag";
import { AuthAppLayout, AuthProvider, userStandaloneRoutes } from "cliver-playbook-app-user";
import { OnboardingPage } from "@/pages/OnboardingPage";

function Centered({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-svh items-center justify-center p-6">
      <div className="max-w-md space-y-3 text-center">{children}</div>
    </div>
  );
}

const routes: RouteObject[] = [
  {
    element: <AuthAppLayout extraNavItems={[...ragNavItems, ...projectNavItems]} />,
    children: [
      ...basicRoutes,
      ...userRoutesWithoutSettings,
      ...adminSettingsRoutes,
      ...ragRoutes,
      ...projectRoutes,
    ],
  },
  ...userStandaloneRoutes,
  ...ragStandaloneRoutes,
  { path: "*", element: <Navigate to="/" replace /> },
];

function AppRoutes() {
  return useRoutes(routes);
}

function Gate() {
  const { t } = useTranslation();
  const queryClientInstance = useQueryClient();
  const onboarding = useQuery({
    queryKey: ["onboarding"],
    queryFn: async () => (await api.get<OnboardingStatus>("/onboarding/status")).data,
    retry: 1,
  });

  if (onboarding.isLoading) {
    return (
      <Centered>
        <p className="text-sm text-muted-foreground">{t("onboarding.loading")}</p>
      </Centered>
    );
  }

  if (onboarding.isError) {
    return (
      <Centered>
        <p className="text-sm font-medium">{t("errors.loadFailed")}</p>
        <p className="text-xs text-muted-foreground">{onboarding.error.message}</p>
        <Button onClick={() => onboarding.refetch()}>{t("onboarding.retry")}</Button>
      </Centered>
    );
  }

  if (onboarding.data && !onboarding.data.completed) {
    return (
      <OnboardingPage
        initialStatus={onboarding.data}
        onChanged={async () => {
          await onboarding.refetch();
          await queryClientInstance.invalidateQueries();
        }}
      />
    );
  }

  return <AppRoutes />;
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <BrowserRouter>
          <AuthProvider>
            <Gate />
            <Toaster richColors position="bottom-right" />
          </AuthProvider>
        </BrowserRouter>
      </ThemeProvider>
    </QueryClientProvider>
  );
}
