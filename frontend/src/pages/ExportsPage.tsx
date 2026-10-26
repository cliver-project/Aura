import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Package } from "lucide-react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";

import { api } from "@/api/client";
import type { ExportBundle, ExportRecipe } from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";

// The backend package checker can run for up to 120 s, so an export request must
// outlast it; the global client timeout would abort a slow but successful export.
const EXPORT_TIMEOUT_MS = 300_000;

function targetSummary(recipe: ExportRecipe): string {
  const platform = recipe.target?.platform?.trim() ?? "";
  const marketplaces = (recipe.target?.marketplaces ?? []).filter(Boolean);
  return [platform, marketplaces.join(", ")].filter(Boolean).join(" · ");
}

function shortChecksum(sha256: string): string {
  return sha256.slice(0, 12);
}

function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function statusVariant(status: string): "success" | "destructive" | "muted" {
  if (status === "succeeded") return "success";
  if (status === "failed") return "destructive";
  return "muted";
}

export function ExportsPage() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();

  const recipes = useQuery({
    queryKey: ["export-recipes"],
    queryFn: async () => (await api.get<ExportRecipe[]>("/export-recipes")).data,
  });
  const history = useQuery({
    queryKey: ["exports"],
    queryFn: async () => (await api.get<ExportBundle[]>("/exports")).data,
  });

  const exportRecipe = useMutation({
    mutationFn: async (recipe: ExportRecipe) =>
      (
        await api.post<ExportBundle>(
          "/exports",
          { recipe: recipe.name },
          { timeout: EXPORT_TIMEOUT_MS },
        )
      ).data,
    onSuccess: () => toast.success(t("exports.succeeded")),
    onError: (error: Error) =>
      toast.error(t("exports.failed"), { description: error.message }),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["export-recipes"] });
      void queryClient.invalidateQueries({ queryKey: ["exports"] });
    },
  });

  const pendingRecipe = exportRecipe.isPending ? exportRecipe.variables?.name : undefined;

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight">{t("exports.title")}</h2>
        <p className="mt-1 text-sm text-muted-foreground">{t("exports.subtitle")}</p>
      </div>

      <section className="space-y-3">
        <h3 className="text-lg font-semibold">{t("exports.recipes")}</h3>
        {recipes.isLoading ? (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {[0, 1, 2].map((index) => (
              <Skeleton key={index} className="h-48 w-full" />
            ))}
          </div>
        ) : recipes.isError ? (
          <Card>
            <CardContent className="space-y-1 py-8 text-center">
              <p className="text-sm font-medium">{t("errors.loadFailed")}</p>
              <p className="text-xs text-muted-foreground">{recipes.error.message}</p>
            </CardContent>
          </Card>
        ) : (recipes.data ?? []).length === 0 ? (
          <Card>
            <CardContent className="py-12 text-center text-sm text-muted-foreground">
              {t("exports.emptyRecipes")}
            </CardContent>
          </Card>
        ) : (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {(recipes.data ?? []).map((recipe) => (
              <Card key={recipe.name}>
                <CardHeader>
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <CardTitle className="truncate">{recipe.name}</CardTitle>
                      <CardDescription className="mt-1">
                        {recipe.description || t("common.noData")}
                      </CardDescription>
                    </div>
                    <div className="flex flex-wrap items-center justify-end gap-1">
                      {recipe.version ? (
                        <Badge variant="muted">v{recipe.version}</Badge>
                      ) : null}
                      <Badge variant={recipe.source === "private" ? "info" : "secondary"}>
                        {recipe.source === "private"
                          ? t("exports.sourcePrivate")
                          : t("exports.sourceBuiltin")}
                      </Badge>
                      <Badge variant={recipe.valid ? "success" : "destructive"}>
                        {recipe.valid ? t("exports.valid") : t("exports.invalid")}
                      </Badge>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="space-y-2 text-xs text-muted-foreground">
                  <p>
                    {t("exports.target")}: {targetSummary(recipe) || t("common.none")}
                  </p>
                  <p>
                    {t("exports.mcp")}: {recipe.mcp_servers.join(", ") || t("common.none")}
                  </p>
                  <p>
                    {t("exports.knowledge")}: {recipe.knowledge.join(", ") || t("common.none")}
                  </p>
                  {recipe.error ? <p className="text-destructive">{recipe.error}</p> : null}
                  <div className="pt-1">
                    <Button
                      size="sm"
                      disabled={!recipe.valid || pendingRecipe === recipe.name}
                      onClick={() => exportRecipe.mutate(recipe)}
                    >
                      <Package className="size-3.5" />
                      {pendingRecipe === recipe.name
                        ? t("exports.exporting")
                        : t("exports.export")}
                    </Button>
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>
        )}
      </section>

      <section className="space-y-3">
        <h3 className="text-lg font-semibold">{t("exports.history")}</h3>
        {history.isLoading ? (
          <div className="space-y-2">
            {[0, 1, 2].map((index) => (
              <Skeleton key={index} className="h-20 w-full" />
            ))}
          </div>
        ) : history.isError ? (
          <Card>
            <CardContent className="space-y-1 py-8 text-center">
              <p className="text-sm font-medium">{t("errors.loadFailed")}</p>
              <p className="text-xs text-muted-foreground">{history.error.message}</p>
            </CardContent>
          </Card>
        ) : (history.data ?? []).length === 0 ? (
          <Card>
            <CardContent className="py-12 text-center text-sm text-muted-foreground">
              {t("exports.emptyHistory")}
            </CardContent>
          </Card>
        ) : (
          <div className="space-y-2">
            {(history.data ?? []).map((bundle) => (
              <Card key={bundle.id}>
                <CardContent className="flex flex-wrap items-start gap-x-4 gap-y-2 p-4">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate font-medium">{bundle.name}</span>
                      {bundle.version ? (
                        <Badge variant="muted">v{bundle.version}</Badge>
                      ) : null}
                      <Badge variant={statusVariant(bundle.status)}>
                        {t(`status.${bundle.status}`, { defaultValue: bundle.status })}
                      </Badge>
                    </div>
                    <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                      {bundle.sha256 ? (
                        <span className="font-mono">
                          {t("exports.checksum")}: {shortChecksum(bundle.sha256)}
                        </span>
                      ) : null}
                      <span>
                        {t("exports.createdAt")}: {formatDate(bundle.created_at)}
                      </span>
                    </div>
                    {bundle.error ? (
                      <p className="text-xs text-destructive">
                        {t("exports.error")}: {bundle.error}
                      </p>
                    ) : null}
                  </div>
                  {bundle.download_url ? (
                    <Button variant="outline" size="sm" asChild>
                      <a href={bundle.download_url} download>
                        <Download className="size-3.5" /> {t("exports.download")}
                      </a>
                    </Button>
                  ) : null}
                </CardContent>
              </Card>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
