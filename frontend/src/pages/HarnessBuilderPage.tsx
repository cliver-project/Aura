import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, CheckCircle2, Circle, ExternalLink, Save, ShieldCheck } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { toast } from "sonner";

import { api } from "@/api/client";
import type {
  ExportRecipeTarget,
  HarnessDetail,
  HarnessSummary,
  HarnessUpdate,
  HarnessValidation,
  HarnessValidationRecord,
  Project,
  ProjectCreate,
} from "@/api/types";
import {
  HarnessPanel,
  HarnessStepList,
  HarnessValidationCard,
  jsonText,
} from "@/components/harness/HarnessBits";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";

const EXPORT_TIMEOUT_MS = 300_000;
const STEP_IDS = ["basics", "input", "output", "skill", "pipeline", "server", "evals", "review"] as const;
type StepId = (typeof STEP_IDS)[number];

interface ServerForm {
  name: string;
  source: string;
  requirements: string;
}

interface EvalForm {
  name: string;
  inputText: string;
  expectedText: string;
}

interface BuilderForm {
  name: string;
  version: string;
  description: string;
  platform: string;
  marketplaces: string;
  inputSchemaText: string;
  resultSchemaText: string;
  skillText: string;
  pipelineText: string;
  servers: ServerForm[];
  evals: EvalForm[];
}

function formFromDetail(detail: HarnessDetail): BuilderForm {
  return {
    name: detail.name,
    version: detail.version,
    description: detail.description,
    platform: String(detail.target?.platform ?? ""),
    marketplaces: (detail.target?.marketplaces ?? []).join(", "),
    inputSchemaText: jsonText(detail.input_schema ?? {}),
    resultSchemaText: jsonText(detail.result_schema ?? {}),
    skillText: detail.skill_md,
    pipelineText: jsonText(detail.pipeline ?? {}),
    servers: detail.local_servers.map((server) => ({
      name: server.name,
      source: server.source,
      requirements: server.requirements,
    })),
    evals: detail.evals.map((testCase) => ({
      name: testCase.name,
      inputText: jsonText(testCase.input),
      expectedText: jsonText(testCase.expected),
    })),
  };
}

function parseObject(text: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(text);
    return value !== null && typeof value === "object" && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

function splitTarget(form: BuilderForm): ExportRecipeTarget | null {
  const platform = form.platform.trim();
  const marketplaces = form.marketplaces
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean);
  if (!platform || marketplaces.length === 0) return null;
  return { platform, marketplaces };
}

function isStepId(value: string | null): value is StepId {
  return value !== null && (STEP_IDS as readonly string[]).includes(value);
}

function StepIcon({ complete }: { complete: boolean }) {
  return complete ? (
    <CheckCircle2 className="size-4 text-emerald-600" />
  ) : (
    <Circle className="size-4 text-muted-foreground" />
  );
}

export function HarnessBuilderPage() {
  const { name } = useParams();
  const isCreate = !name;
  const navigate = useNavigate();
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const initialStep = searchParams.get("step");
  const [step, setStep] = useState<StepId>(isStepId(initialStep) ? initialStep : "basics");
  const [form, setForm] = useState<BuilderForm | null>(null);
  const [dirtySteps, setDirtySteps] = useState<Set<StepId>>(new Set());
  const [saving, setSaving] = useState(false);
  const [validating, setValidating] = useState(false);
  const [validation, setValidation] = useState<HarnessValidation | null>(null);
  const initializedKey = useRef<string | null>(null);
  const [template, setTemplate] = useState(searchParams.get("template") ?? "");
  const [createName, setCreateName] = useState("");
  const [createVersion, setCreateVersion] = useState("0.1.0");
  const [createDescription, setCreateDescription] = useState("");
  const [createPlatform, setCreatePlatform] = useState("generic");
  const [createMarketplaces, setCreateMarketplaces] = useState("local");
  const [creating, setCreating] = useState(false);

  const detailQuery = useQuery({
    queryKey: ["harness", name],
    queryFn: async () => (await api.get<HarnessDetail>(`/harnesses/${name}`)).data,
    enabled: Boolean(name),
  });
  const recipesQuery = useQuery({
    queryKey: ["harnesses"],
    queryFn: async () => (await api.get<HarnessSummary[]>("/harnesses")).data,
    enabled: isCreate,
  });
  const detail = detailQuery.data;

  const applyDetail = (next: HarnessDetail) => {
    initializedKey.current = `${next.name}:${next.builder?.updated_at ?? ""}`;
    setForm(formFromDetail(next));
    setDirtySteps(new Set());
    setValidation(null);
    queryClient.setQueryData(["harness", next.name], next);
    void queryClient.invalidateQueries({ queryKey: ["harnesses"] });
  };

  useEffect(() => {
    if (!detail) return;
    const key = `${detail.name}:${detail.builder?.updated_at ?? ""}`;
    if (initializedKey.current === key) return;
    initializedKey.current = key;
    setForm(formFromDetail(detail));
    setDirtySteps(new Set());
  }, [detail]);

  const templates = useMemo(
    () =>
      (recipesQuery.data ?? []).filter(
        (recipe) => recipe.valid && recipe.source === "private",
      ),
    [recipesQuery.data],
  );
  // No template is hard-coded: a `?template=` selection only wins while it is
  // an available valid recipe; otherwise the first available template is used.
  const selectedTemplate =
    templates.find((recipe) => recipe.name === template)?.name ?? templates[0]?.name ?? "";

  const markDirty = (changed: StepId) => {
    setDirtySteps((current) => {
      if (current.has(changed)) return current;
      const next = new Set(current);
      next.add(changed);
      return next;
    });
  };

  const updateField = <K extends keyof BuilderForm>(key: K, value: BuilderForm[K], changed: StepId) => {
    setForm((current) => (current ? { ...current, [key]: value } : current));
    markDirty(changed);
  };

  const failJson = () => {
    toast.error(t("harness.builder.invalidJson"));
    return null;
  };

  const buildPayload = (targetStep: StepId): HarnessUpdate | null => {
    if (!form) return null;
    if (targetStep === "basics") {
      const target = splitTarget(form);
      if (!target) {
        toast.error(t("harness.builder.targetRequired"));
        return null;
      }
      return {
        version: form.version,
        description: form.description,
        target,
      };
    }
    if (targetStep === "input") {
      const schema = parseObject(form.inputSchemaText);
      return schema ? { input_schema: schema } : failJson();
    }
    if (targetStep === "output") {
      const schema = parseObject(form.resultSchemaText);
      return schema ? { result_schema: schema } : failJson();
    }
    if (targetStep === "skill") {
      if (!form.skillText.trim()) {
        toast.error(t("harness.builder.valueRequired"));
        return null;
      }
      return { skill_md: form.skillText };
    }
    if (targetStep === "pipeline") {
      const pipeline = parseObject(form.pipelineText);
      return pipeline ? { pipeline } : failJson();
    }
    if (targetStep === "server") {
      if (form.servers.some((server) => !server.source.trim())) {
        toast.error(t("harness.builder.valueRequired"));
        return null;
      }
      return {
        local_servers: form.servers.map((server) => ({
          name: server.name,
          source: server.source,
          requirements: server.requirements,
        })),
      };
    }
    if (targetStep === "evals") {
      const evals: NonNullable<HarnessUpdate["evals"]> = [];
      for (const testCase of form.evals) {
        const input = parseObject(testCase.inputText);
        const expected = parseObject(testCase.expectedText);
        if (!input || !expected) return failJson();
        evals.push({ name: testCase.name, input, expected });
      }
      return { evals };
    }
    return {};
  };

  const saveStep = async (targetStep: StepId, silent = false): Promise<boolean> => {
    if (!form || targetStep === "review") return true;
    const payload = buildPayload(targetStep);
    if (!payload) return false;
    setSaving(true);
    try {
      const { data } = await api.patch<HarnessDetail>(`/harnesses/${form.name}`, payload);
      applyDetail(data);
      if (!silent) toast.success(t("harness.builder.saved"));
      return true;
    } catch (error) {
      toast.error(t("harness.builder.saveFailed"), {
        description: error instanceof Error ? error.message : String(error),
      });
      return false;
    } finally {
      setSaving(false);
    }
  };

  const goToStep = async (nextStep: StepId) => {
    if (nextStep === step) return;
    if (dirtySteps.has(step)) {
      const saved = await saveStep(step, true);
      if (!saved) return;
    }
    setStep(nextStep);
    setSearchParams({ step: nextStep }, { replace: true });
  };

  const runValidation = async () => {
    if (!form) return;
    if (dirtySteps.has(step)) {
      const saved = await saveStep(step, true);
      if (!saved) return;
    }
    setValidating(true);
    try {
      const { data } = await api.post<HarnessValidation>(
        `/harnesses/${form.name}/validate`,
        undefined,
        { timeout: EXPORT_TIMEOUT_MS },
      );
      setValidation(data);
      if (data.valid) toast.success(t("harness.validation.passed"));
      else toast.error(t("harness.validation.failed"));
      void queryClient.invalidateQueries({ queryKey: ["harness", name] });
      void queryClient.invalidateQueries({ queryKey: ["harnesses"] });
    } catch (error) {
      toast.error(t("harness.validation.failed"), {
        description: error instanceof Error ? error.message : String(error),
      });
    } finally {
      setValidating(false);
    }
  };

  const create = async () => {
    const target = splitTarget({
      name: createName,
      version: createVersion,
      description: createDescription,
      platform: createPlatform,
      marketplaces: createMarketplaces,
      inputSchemaText: "{}",
      resultSchemaText: "{}",
      skillText: "",
      pipelineText: "{}",
      servers: [],
      evals: [],
    });
    if (!selectedTemplate || !target) {
      toast.error(t("harness.builder.targetRequired"));
      return;
    }
    setCreating(true);
    try {
      const payload: ProjectCreate = {
        name: createName,
        slug: createName,
        template: selectedTemplate,
        version: createVersion,
        description: createDescription,
        kind: "harness",
        pipeline_template: "harness-builder",
        target,
      };
      const { data } = await api.post<Project>("/projects", payload, {
        timeout: EXPORT_TIMEOUT_MS,
      });
      toast.success(t("harness.builder.created"));
      setStep("input");
      navigate(`/harness/${data.slug}/edit?step=input`);
    } catch (error) {
      toast.error(t("harness.builder.createFailed"), {
        description: error instanceof Error ? error.message : String(error),
      });
    } finally {
      setCreating(false);
    }
  };

  if (isCreate) {
    return (
      <div className="space-y-6">
        <div className="space-y-2">
          <Button variant="ghost" size="sm" asChild className="-ml-2">
            <Link to="/harness">
              <ArrowLeft className="size-4" />
              {t("harness.back")}
            </Link>
          </Button>
          <h2 className="text-2xl font-semibold tracking-tight">{t("harness.create")}</h2>
          <p className="max-w-3xl text-sm text-muted-foreground">
            {t("harness.builder.createIntro")}
          </p>
        </div>
        <Card>
          <CardHeader>
            <CardTitle>{t("harness.steps.basics")}</CardTitle>
            <CardDescription>{t("harness.builder.stepHints.basics")}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid gap-4 md:grid-cols-2">
              <div className="space-y-2">
                <Label htmlFor="harness-template">{t("harness.builder.template")}</Label>
                <Select
                  id="harness-template"
                  value={selectedTemplate}
                  onChange={(event) => setTemplate(event.target.value)}
                >
                  {templates.map((recipe) => (
                    <option key={recipe.name} value={recipe.name}>
                      {recipe.name}
                    </option>
                  ))}
                </Select>
                <p className="text-xs text-muted-foreground">{t("harness.builder.templateHint")}</p>
                {recipesQuery.isError ? (
                  <p className="text-xs text-destructive">{recipesQuery.error.message}</p>
                ) : null}
                {!recipesQuery.isLoading && templates.length === 0 ? (
                  <p className="text-xs text-destructive">{t("harness.builder.noTemplates")}</p>
                ) : null}
              </div>
              <div className="space-y-2">
                <Label htmlFor="harness-name">{t("harness.builder.name")}</Label>
                <Input
                  id="harness-name"
                  value={createName}
                  placeholder={t("harness.builder.namePlaceholder")}
                  onChange={(event) => setCreateName(event.target.value)}
                />
                <p className="text-xs text-muted-foreground">{t("harness.builder.nameHint")}</p>
              </div>
            </div>
            <div className="space-y-2">
              <Label htmlFor="harness-description">{t("harness.builder.description")}</Label>
              <Textarea
                id="harness-description"
                value={createDescription}
                onChange={(event) => setCreateDescription(event.target.value)}
              />
            </div>
            <div className="grid gap-4 md:grid-cols-3">
              <div className="space-y-2">
                <Label htmlFor="harness-version">{t("harness.builder.version")}</Label>
                <Input
                  id="harness-version"
                  value={createVersion}
                  onChange={(event) => setCreateVersion(event.target.value)}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="harness-platform">{t("harness.builder.platform")}</Label>
                <Input
                  id="harness-platform"
                  value={createPlatform}
                  onChange={(event) => setCreatePlatform(event.target.value)}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="harness-marketplaces">{t("harness.builder.marketplaces")}</Label>
                <Input
                  id="harness-marketplaces"
                  value={createMarketplaces}
                  onChange={(event) => setCreateMarketplaces(event.target.value)}
                />
              </div>
            </div>
            <div className="flex justify-end">
              <Button
                disabled={
                  creating ||
                  recipesQuery.isLoading ||
                  !selectedTemplate ||
                  !createName.trim()
                }
                onClick={() => void create()}
              >
                {creating ? t("harness.builder.creating") : t("harness.builder.createContinue")}
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  if (detailQuery.isLoading) {
    return <Skeleton className="h-[36rem] w-full" />;
  }
  if (detailQuery.isError) {
    return (
      <Card>
        <CardContent className="space-y-2 py-10 text-center">
          <p className="text-sm font-medium">{t("errors.loadFailed")}</p>
          <p className="text-xs text-muted-foreground">{detailQuery.error.message}</p>
          <Button variant="outline" onClick={() => detailQuery.refetch()}>
            {t("harness.retry")}
          </Button>
        </CardContent>
      </Card>
    );
  }
  if (detail && !detail.editable) {
    return (
      <Card>
        <CardContent className="space-y-3 py-10 text-center">
          <p className="text-sm font-medium">{t("harness.builder.readOnly")}</p>
          <div className="flex justify-center gap-2">
            <Button variant="outline" asChild>
              <Link to={`/harness/${detail.name}`}>{t("harness.open")}</Link>
            </Button>
            <Button asChild>
              <Link to="/harness/new">{t("harness.create")}</Link>
            </Button>
          </div>
        </CardContent>
      </Card>
    );
  }
  if (!form || !detail) {
    return <Skeleton className="h-[36rem] w-full" />;
  }

  const currentIndex = STEP_IDS.indexOf(step);
  const completeSteps = new Set(
    detail.steps.filter((candidate) => candidate.complete).map((candidate) => candidate.id),
  );
  const savedValidation = validation ?? detail.builder?.last_validation ?? null;
  const validationRecord: HarnessValidationRecord | null = savedValidation
    ? {
        ...savedValidation,
        stale: Boolean(
          ("stale" in savedValidation && savedValidation.stale) || dirtySteps.size,
        ),
      }
    : null;
  const reviewComplete = Boolean(validationRecord?.valid && !validationRecord.stale);
  const stepComplete = (candidate: StepId): boolean =>
    candidate === "review" ? reviewComplete : completeSteps.has(candidate);
  const updateEval = (index: number, field: "inputText" | "expectedText", value: string) => {
    setForm((current) => {
      if (!current) return current;
      const evals = current.evals.map((testCase, position) =>
        position === index ? { ...testCase, [field]: value } : testCase,
      );
      return { ...current, evals };
    });
    markDirty("evals");
  };
  const updateServer = (
    index: number,
    field: "source" | "requirements",
    value: string,
  ) => {
    setForm((current) => {
      if (!current) return current;
      const servers = current.servers.map((server, position) =>
        position === index ? { ...server, [field]: value } : server,
      );
      return { ...current, servers };
    });
    markDirty("server");
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-2">
          <Button variant="ghost" size="sm" asChild className="-ml-2">
            <Link to={`/harness/${form.name}`}>
              <ArrowLeft className="size-4" />
              {t("harness.back")}
            </Link>
          </Button>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-2xl font-semibold tracking-tight">{form.name}</h2>
            <Badge variant="info">{t("harness.edit")}</Badge>
            {dirtySteps.size ? <Badge variant="muted">{t("harness.builder.unsaved")}</Badge> : null}
          </div>
          <p className="max-w-3xl text-sm text-muted-foreground">
            {t("harness.builder.editIntro")}
          </p>
        </div>
        <Button variant="outline" asChild>
          <Link to={`/harness/${form.name}`}>
            <ExternalLink className="size-4" />
            {t("harness.open")}
          </Link>
        </Button>
      </div>

      <div className="grid gap-4 lg:grid-cols-[15rem_minmax(0,1fr)]">
        <Card className="h-fit">
          <CardContent className="space-y-1 p-2">
            {STEP_IDS.map((candidate, index) => {
              const complete = stepComplete(candidate);
              return (
                <button
                  key={candidate}
                  type="button"
                  onClick={() => void goToStep(candidate)}
                  className={`flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-sm transition-colors ${
                    step === candidate
                      ? "bg-muted font-medium text-foreground"
                      : "text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                  }`}
                >
                  <StepIcon complete={complete} />
                  <span className="min-w-0 flex-1 truncate">
                    {index + 1}. {t(`harness.steps.${candidate}`)}
                  </span>
                  {dirtySteps.has(candidate) ? (
                    <span className="size-2 rounded-full bg-amber-500" aria-hidden />
                  ) : null}
                </button>
              );
            })}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center gap-2">
              <CardTitle>{t(`harness.steps.${step}`)}</CardTitle>
              <Badge variant="muted">
                {currentIndex + 1} / {STEP_IDS.length}
              </Badge>
            </div>
            <CardDescription>{t(`harness.builder.stepHints.${step}`)}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {step === "basics" ? (
              <>
                <div className="grid gap-4 md:grid-cols-3">
                  <div className="space-y-2">
                    <Label htmlFor="edit-version">{t("harness.builder.version")}</Label>
                    <Input
                      id="edit-version"
                      value={form.version}
                      onChange={(event) => updateField("version", event.target.value, "basics")}
                    />
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="edit-platform">{t("harness.builder.platform")}</Label>
                    <Input
                      id="edit-platform"
                      value={form.platform}
                      onChange={(event) => updateField("platform", event.target.value, "basics")}
                    />
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="edit-marketplaces">{t("harness.builder.marketplaces")}</Label>
                    <Input
                      id="edit-marketplaces"
                      value={form.marketplaces}
                      onChange={(event) =>
                        updateField("marketplaces", event.target.value, "basics")
                      }
                    />
                  </div>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="edit-description">{t("harness.builder.description")}</Label>
                  <Textarea
                    id="edit-description"
                    value={form.description}
                    onChange={(event) =>
                      updateField("description", event.target.value, "basics")
                    }
                  />
                </div>
              </>
            ) : null}

            {step === "input" ? (
              <Textarea
                className="min-h-[28rem] font-mono text-xs"
                value={form.inputSchemaText}
                onChange={(event) =>
                  updateField("inputSchemaText", event.target.value, "input")
                }
              />
            ) : null}

            {step === "output" ? (
              <Textarea
                className="min-h-[28rem] font-mono text-xs"
                value={form.resultSchemaText}
                onChange={(event) =>
                  updateField("resultSchemaText", event.target.value, "output")
                }
              />
            ) : null}

            {step === "skill" ? (
              <Textarea
                className="min-h-[36rem] font-mono text-xs"
                value={form.skillText}
                onChange={(event) => updateField("skillText", event.target.value, "skill")}
              />
            ) : null}

            {step === "pipeline" ? (
              <Textarea
                className="min-h-[32rem] font-mono text-xs"
                value={form.pipelineText}
                onChange={(event) =>
                  updateField("pipelineText", event.target.value, "pipeline")
                }
              />
            ) : null}

            {step === "server" ? (
              <div className="space-y-6">
                {form.servers.map((server, index) => (
                  <div key={server.name} className="space-y-3">
                    <div>
                      <h4 className="text-sm font-medium">{server.name}</h4>
                      <p className="text-xs text-muted-foreground">
                        {t("harness.builder.serverHint")}
                      </p>
                    </div>
                    <Textarea
                      className="min-h-[26rem] font-mono text-xs"
                      value={server.source}
                      onChange={(event) => updateServer(index, "source", event.target.value)}
                    />
                    <div className="space-y-2">
                      <Label>{t("harness.builder.requirements")}</Label>
                      <Textarea
                        className="min-h-24 font-mono text-xs"
                        value={server.requirements}
                        onChange={(event) =>
                          updateServer(index, "requirements", event.target.value)
                        }
                      />
                    </div>
                  </div>
                ))}
              </div>
            ) : null}

            {step === "evals" ? (
              <div className="space-y-6">
                {form.evals.map((testCase, index) => (
                  <div key={testCase.name} className="space-y-3">
                    <h4 className="text-sm font-medium">{testCase.name}</h4>
                    <div className="grid gap-4 lg:grid-cols-2">
                      <div className="space-y-2">
                        <Label>{t("harness.evalInput")}</Label>
                        <Textarea
                          className="min-h-64 font-mono text-xs"
                          value={testCase.inputText}
                          onChange={(event) =>
                            updateEval(index, "inputText", event.target.value)
                          }
                        />
                      </div>
                      <div className="space-y-2">
                        <Label>{t("harness.evalExpected")}</Label>
                        <Textarea
                          className="min-h-64 font-mono text-xs"
                          value={testCase.expectedText}
                          onChange={(event) =>
                            updateEval(index, "expectedText", event.target.value)
                          }
                        />
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            ) : null}

            {step === "review" ? (
              <div className="space-y-6">
                <HarnessStepList steps={detail.steps} />
                {validationRecord ? (
                  <HarnessValidationCard
                    record={validationRecord}
                    output={validation?.output}
                  />
                ) : (
                  <p className="text-sm text-muted-foreground">
                    {t("harness.builder.notValidated")}
                  </p>
                )}
                <Button
                  variant="outline"
                  disabled={validating || saving}
                  onClick={() => void runValidation()}
                >
                  <ShieldCheck className="size-4" />
                  {validating ? t("harness.validation.running") : t("harness.validate")}
                </Button>
                <HarnessPanel
                  title={t("harness.builder.exportHintTitle")}
                  value={t("harness.builder.exportHint")}
                />
              </div>
            ) : null}

            <div className="flex flex-wrap justify-between gap-2 border-t pt-4">
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  disabled={saving || currentIndex === 0}
                  onClick={() => void goToStep(STEP_IDS[currentIndex - 1])}
                >
                  {t("harness.builder.previous")}
                </Button>
                {step !== "review" ? (
                  <Button
                    variant="outline"
                    disabled={saving}
                    onClick={() => void saveStep(step)}
                  >
                    <Save className="size-4" />
                    {t("harness.builder.save")}
                  </Button>
                ) : null}
              </div>
              {step !== "review" ? (
                <Button
                  disabled={saving}
                  onClick={() => void goToStep(STEP_IDS[currentIndex + 1])}
                >
                  {t("harness.builder.saveContinue")}
                </Button>
              ) : (
                <Button asChild>
                  <Link to={`/harness/${form.name}`}>
                    {t("harness.builder.finish")}
                    <ExternalLink className="size-4" />
                  </Link>
                </Button>
              )}
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
