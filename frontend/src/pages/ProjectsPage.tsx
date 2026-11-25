import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, Plus } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router-dom";
import { toast } from "sonner";

import { api } from "@/api/client";
import type {
  HarnessSummary,
  Project,
  ProjectCreate,
  ProjectKind,
  ProjectPipeline,
} from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { formatDate } from "@/lib/utils";

type KindFilter = "all" | ProjectKind;

const DEFAULT_PIPELINES: Record<ProjectKind, string> = {
  code: "code-default",
  harness: "harness-builder",
};

export function ProjectsPage() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [kindFilter, setKindFilter] = useState<KindFilter>("all");
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [description, setDescription] = useState("");
  const [kind, setKind] = useState<ProjectKind>("code");
  const [pipeline, setPipeline] = useState(DEFAULT_PIPELINES.code);
  const [codeTemplate, setCodeTemplate] = useState("python-web");
  const [harnessTemplate, setHarnessTemplate] = useState("");

  const projects = useQuery({
    queryKey: ["projects", kindFilter],
    queryFn: async () =>
      (
        await api.get<Project[]>("/projects", {
          params: kindFilter === "all" ? undefined : { kind: kindFilter },
        })
      ).data,
  });

  const pipelines = useQuery({
    queryKey: ["project-pipelines"],
    queryFn: async () => (await api.get<ProjectPipeline[]>("/project-pipelines")).data,
  });

  const recipes = useQuery({
    queryKey: ["harnesses"],
    queryFn: async () => (await api.get<HarnessSummary[]>("/harnesses")).data,
    enabled: open && kind === "harness",
  });

  const create = useMutation({
    mutationFn: async (payload: ProjectCreate) =>
      (await api.post<Project>("/projects", payload)).data,
    onSuccess: (project) => {
      toast.success(t("projects.create"));
      setOpen(false);
      setName("");
      setSlug("");
      setDescription("");
      setKind("code");
      setPipeline(DEFAULT_PIPELINES.code);
      setCodeTemplate("python-web");
      setHarnessTemplate("");
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
      void queryClient.invalidateQueries({ queryKey: ["harnesses"] });
      navigate(
        project.kind === "harness"
          ? `/harness/${project.slug}`
          : `/projects/${project.id}`,
      );
    },
    onError: (error: Error) => toast.error(error.message),
  });

  const kindPipelines = (pipelines.data ?? []).filter((item) => item.kind === kind);
  const selectedPipeline =
    kindPipelines.find((item) => item.name === pipeline)?.name ??
    kindPipelines[0]?.name ??
    DEFAULT_PIPELINES[kind];
  const selectedPipelineInfo = kindPipelines.find(
    (item) => item.name === selectedPipeline,
  );
  // New harness projects clone an existing harness project; built-in recipe
  // seeds are not offered as creation templates.
  const harnessTemplates = (recipes.data ?? []).filter(
    (recipe) => recipe.source === "private",
  );
  const selectedHarnessTemplate = harnessTemplate || harnessTemplates[0]?.name || "";
  const pipelineTitle = (item: ProjectPipeline) =>
    t(`projects.pipelineNames.${item.name}`, { defaultValue: item.title });
  const pipelineDescription = (item: ProjectPipeline) =>
    t(`projects.pipelineDescriptions.${item.name}`, { defaultValue: item.description });

  const handleKind = (next: ProjectKind) => {
    setKind(next);
    setPipeline(DEFAULT_PIPELINES[next]);
  };

  const submit = () => {
    create.mutate({
      name,
      slug,
      description,
      kind,
      pipeline_template: selectedPipeline,
      template: kind === "harness" ? selectedHarnessTemplate : codeTemplate,
    });
  };

  const canSubmit =
    Boolean(name.trim()) && (kind === "code" || Boolean(selectedHarnessTemplate));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">{t("projects.title")}</h2>
          <p className="mt-1 text-sm text-muted-foreground">{t("projects.subtitle")}</p>
        </div>
        <Button onClick={() => setOpen(true)}>
          <Plus className="size-4" /> {t("projects.newProject")}
        </Button>
      </div>

      <Tabs
        value={kindFilter}
        onChange={(value) => setKindFilter(value as KindFilter)}
        tabs={[
          { value: "all", label: t("common.all") },
          { value: "code", label: t("projects.kindCode") },
          { value: "harness", label: t("projects.kindHarness") },
        ]}
      />

      {projects.isLoading ? (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((index) => (
            <Skeleton key={index} className="h-40 w-full" />
          ))}
        </div>
      ) : (projects.data ?? []).length === 0 ? (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 py-14 text-center">
            <div className="text-lg font-medium">{t("projects.empty")}</div>
            <p className="max-w-md text-sm text-muted-foreground">{t("projects.emptyHint")}</p>
            <Button onClick={() => setOpen(true)}>
              <Plus className="size-4" /> {t("projects.create")}
            </Button>
          </CardContent>
        </Card>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {(projects.data ?? []).map((project) => (
            <Card key={project.id} className="flex flex-col">
              <CardHeader>
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <CardTitle className="truncate">{project.name}</CardTitle>
                      <Badge variant={project.kind === "harness" ? "info" : "muted"}>
                        {project.kind === "harness"
                          ? t("projects.kindHarness")
                          : t("projects.kindCode")}
                      </Badge>
                    </div>
                    <CardDescription className="mt-1 truncate">{project.slug}</CardDescription>
                  </div>
                  <Button variant="ghost" size="icon" asChild>
                    <a href={project.repo_url} target="_blank" rel="noreferrer" title={t("projects.openRepo")}>
                      <ExternalLink className="size-4" />
                    </a>
                  </Button>
                </div>
              </CardHeader>
              <CardContent className="flex flex-1 flex-col justify-between gap-4">
                <p className="line-clamp-3 text-sm text-muted-foreground">
                  {project.description || t("common.noData")}
                </p>
                <div className="flex items-center justify-between text-xs text-muted-foreground">
                  <span>
                    {project.kind === "harness"
                      ? t(`projects.pipelineNames.${project.pipeline_template}`, {
                          defaultValue: project.pipeline_template,
                        })
                      : t("projects.requirementCount", { count: project.requirement_count })}
                  </span>
                  <span>{formatDate(project.created_at)}</span>
                </div>
                <Button variant="outline" asChild>
                  <Link
                    to={
                      project.kind === "harness"
                        ? `/harness/${project.slug}`
                        : `/projects/${project.id}`
                    }
                  >
                    {project.kind === "harness"
                      ? t("projects.openHarness")
                      : t("requirements.viewDetails")}
                  </Link>
                </Button>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title={t("projects.newProject")}
        description={t("projects.subtitle")}
        footer={
          <>
            <Button variant="outline" onClick={() => setOpen(false)}>
              {t("common.cancel")}
            </Button>
            <Button disabled={!canSubmit || create.isPending} onClick={submit}>
              {create.isPending ? t("common.creating") : t("projects.create")}
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="project-kind">{t("projects.kind")}</Label>
            <Select
              id="project-kind"
              value={kind}
              onChange={(event) => handleKind(event.target.value as ProjectKind)}
            >
              <option value="code">{t("projects.kindCode")}</option>
              <option value="harness">{t("projects.kindHarness")}</option>
            </Select>
            <p className="text-xs text-muted-foreground">
              {kind === "harness"
                ? t("projects.kindHarnessHint")
                : t("projects.kindCodeHint")}
            </p>
          </div>
          <div className="space-y-2">
            <Label htmlFor="project-pipeline">{t("projects.pipeline")}</Label>
            <Select
              id="project-pipeline"
              value={selectedPipeline}
              onChange={(event) => setPipeline(event.target.value)}
            >
              {kindPipelines.map((item) => (
                <option key={item.name} value={item.name}>
                  {pipelineTitle(item)}
                </option>
              ))}
            </Select>
            <p className="text-xs text-muted-foreground">
              {selectedPipelineInfo
                ? pipelineDescription(selectedPipelineInfo)
                : t("projects.pipelineHint")}
            </p>
            {pipelines.isError ? (
              <p className="text-xs text-destructive">{pipelines.error.message}</p>
            ) : null}
          </div>
          <div className="space-y-2">
            <Label htmlFor="project-name">{t("projects.name")}</Label>
            <Input
              id="project-name"
              value={name}
              placeholder={t("projects.namePlaceholder")}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="project-slug">{t("projects.slug")}</Label>
            <Input
              id="project-slug"
              value={slug}
              placeholder="my-content-site"
              onChange={(event) => setSlug(event.target.value)}
            />
            <p className="text-xs text-muted-foreground">{t("projects.slugHint")}</p>
          </div>
          <div className="space-y-2">
            <Label htmlFor="project-description">{t("projects.description")}</Label>
            <Textarea
              id="project-description"
              value={description}
              placeholder={t("projects.descriptionPlaceholder")}
              onChange={(event) => setDescription(event.target.value)}
            />
          </div>
          {kind === "harness" ? (
            <div className="space-y-2">
              <Label htmlFor="project-harness-template">{t("projects.harnessTemplate")}</Label>
              <Select
                id="project-harness-template"
                value={selectedHarnessTemplate}
                onChange={(event) => setHarnessTemplate(event.target.value)}
              >
                {harnessTemplates.map((recipe) => (
                  <option key={recipe.name} value={recipe.name}>
                    {recipe.name}
                  </option>
                ))}
              </Select>
              <p className="text-xs text-muted-foreground">
                {t("projects.harnessTemplateHint")}
              </p>
              {recipes.isError ? (
                <p className="text-xs text-destructive">{recipes.error.message}</p>
              ) : null}
              {!recipes.isLoading && harnessTemplates.length === 0 ? (
                <p className="text-xs text-destructive">{t("projects.noHarnessTemplates")}</p>
              ) : null}
            </div>
          ) : (
            <div className="space-y-2">
              <Label htmlFor="project-template">{t("projects.template")}</Label>
              <Select
                id="project-template"
                value={codeTemplate}
                onChange={(event) => setCodeTemplate(event.target.value)}
              >
                <option value="python-web">{t("projects.templatePythonWeb")}</option>
                <option value="blank">{t("projects.templateBlank")}</option>
              </Select>
              <p className="text-xs text-muted-foreground">
                {codeTemplate === "python-web"
                  ? t("projects.templatePythonWebHint")
                  : t("projects.templateBlankHint")}
              </p>
            </div>
          )}
        </div>
      </Modal>
    </div>
  );
}
