import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, ExternalLink, Package, Plus } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { toast } from "sonner";

import { api } from "@/api/client";
import type { ExportBundle, HarnessSummary, Project } from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";

// The backend package checker can run for up to 120 s, so an export request must
// outlast it; the global client timeout would abort a slow but successful export.
const EXPORT_TIMEOUT_MS = 300_000;

function targetSummary(recipe: HarnessSummary | undefined): string {
  const platform = recipe?.target?.platform?.trim() ?? "";
  const marketplaces = (recipe?.target?.marketplaces ?? []).filter(Boolean);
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

  // Harness projects are the harnesses. Recipes are only joined in for the
  // version, target, MCP, and validity metadata; built-in recipes are templates
  // offered by the creation wizard, never listed as harnesses here.
  const projects = useQuery({
    queryKey: ["projects", "harness"],
    queryFn: async () => (await api.get<Project[]>("/projects", { params: { kind: "harness" } })).data,
  });
  const recipes = useQuery({
    queryKey: ["harnesses"],
    queryFn: async () => (await api.get<HarnessSummary[]>("/harnesses")).data,
  });
  const history = useQuery({
    queryKey: ["exports"],
    queryFn: async () => (await api.get<ExportBundle[]>("/exports")).data,
  });

  const exportRecipe = useMutation({
    mutationFn: async (name: string) =>
      (
        await api.post<ExportBundle>(
          "/exports",
          { recipe: name },
          { timeout: EXPORT_TIMEOUT_MS },
        )
      ).data,
    onSuccess: () => toast.success(t("exports.succeeded")),
    onError: (error: Error) =>
      toast.error(t("exports.failed"), { description: error.message }),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["harnesses"] });
      void queryClient.invalidateQueries({ queryKey: ["exports"] });
    },
  });

  const pendingRecipe = exportRecipe.isPending ? exportRecipe.variables : undefined;
  const recipeByName = new Map((recipes.data ?? []).map((recipe) => [recipe.name, recipe]));
  const harnessProjects = projects.data ?? [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">{t("exports.title")}</h2>
          <p className="mt-1 text-sm text-muted-foreground">{t("exports.subtitle")}</p>
        </div>
        <Button asChild>
          <Link to="/harness/new">
            <Plus className="size-4" />
            {t("harness.create")}
          </Link>
        </Button>
      </div>

      <section className="space-y-3">
        <h3 className="text-lg font-semibold">{t("exports.projects")}</h3>
        {projects.isLoading ? (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {[0, 1, 2].map((index) => (
              <Skeleton key={index} className="h-48 w-full" />
            ))}
          </div>
        ) : projects.isError ? (
          <Card>
            <CardContent className="space-y-1 py-8 text-center">
              <p className="text-sm font-medium">{t("errors.loadFailed")}</p>
              <p className="text-xs text-muted-foreground">{projects.error.message}</p>
            </CardContent>
          </Card>
        ) : harnessProjects.length === 0 ? (
          <Card>
            <CardContent className="flex flex-col items-center gap-3 py-12 text-center">
              <p className="text-sm text-muted-foreground">{t("exports.emptyProjects")}</p>
              <Button asChild>
                <Link to="/harness/new">
                  <Plus className="size-4" />
                  {t("harness.create")}
                </Link>
              </Button>
            </CardContent>
          </Card>
        ) : (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {harnessProjects.map((project) => {
              const recipe = recipeByName.get(project.slug);
              const valid = recipe?.valid ?? true;
              return (
                <Card key={project.id} className="flex flex-col">
                  <CardHeader>
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <CardTitle className="truncate">
                          <Link className="hover:underline" to={`/harness/${project.slug}`}>
                            {project.name}
                          </Link>
                        </CardTitle>
                        <CardDescription className="mt-1 truncate">
                          {project.description || project.slug}
                        </CardDescription>
                      </div>
                      <div className="flex flex-wrap items-center justify-end gap-1">
                        {recipe?.version ? (
                          <Badge variant="muted">v{recipe.version}</Badge>
                        ) : null}
                        <Badge variant={valid ? "success" : "destructive"}>
                          {valid ? t("exports.valid") : t("exports.invalid")}
                        </Badge>
                      </div>
                    </div>
                  </CardHeader>
                  <CardContent className="flex flex-1 flex-col justify-between gap-3 text-xs text-muted-foreground">
                    <div className="space-y-2">
                      <p>
                        {t("harness.builder.template")}: {project.template || t("common.none")}
                      </p>
                      <p>
                        {t("exports.target")}: {targetSummary(recipe) || t("common.none")}
                      </p>
                      <p>
                        {t("exports.mcp")}:{" "}
                        {[...(recipe?.mcp_servers ?? []), ...(recipe?.local_mcp_servers ?? [])].join(
                          ", ",
                        ) || t("common.none")}
                      </p>
                      <p>
                        {t("exports.knowledge")}:{" "}
                        {recipe?.knowledge.join(", ") || t("common.none")}
                      </p>
                      {recipe?.error ? <p className="text-destructive">{recipe.error}</p> : null}
                    </div>
                    <div className="flex flex-wrap gap-2 pt-1">
                      <Button variant="outline" size="sm" asChild>
                        <Link to={`/harness/${project.slug}`}>{t("harness.open")}</Link>
                      </Button>
                      {project.repo_url ? (
                        <Button variant="ghost" size="sm" asChild>
                          <a href={project.repo_url} target="_blank" rel="noreferrer">
                            <ExternalLink className="size-3.5" />
                            {t("projects.openRepo")}
                          </a>
                        </Button>
                      ) : null}
                      <Button
                        size="sm"
                        disabled={!valid || pendingRecipe === project.slug}
                        onClick={() => exportRecipe.mutate(project.slug)}
                      >
                        <Package className="size-3.5" />
                        {pendingRecipe === project.slug
                          ? t("exports.exporting")
                          : t("exports.export")}
                      </Button>
                    </div>
                  </CardContent>
                </Card>
              );
            })}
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
