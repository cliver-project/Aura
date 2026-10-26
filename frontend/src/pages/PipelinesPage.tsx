import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronUp, Pencil, Plus, RefreshCw, Trash2, TriangleAlert } from "lucide-react";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";

import { api } from "@/api/client";
import type {
  McpServer,
  PipelineTemplate,
  PipelineTemplateDetail,
  PipelineTemplateStep,
  Skill,
} from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Modal } from "@/components/ui/modal";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";

const NAME_PATTERN = /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/;
const STEP_NAME_PATTERN = /^[a-z][a-z0-9_-]*$/;

type McpMode = "none" | "all" | "specific";

interface Draft {
  name: string;
  description: string;
  runner: string;
  tools: string;
  mcpMode: McpMode;
  mcpNames: string[];
  commit: boolean;
  result_status: string;
  notes: string;
  steps: PipelineTemplateStep[];
}

const EMPTY_STEP: PipelineTemplateStep = { name: "", title: "", skill: "", deliverable: "" };

function emptyDraft(): Draft {
  return {
    name: "",
    description: "",
    runner: "cliver",
    tools: "read-only",
    mcpMode: "none",
    mcpNames: [],
    commit: true,
    result_status: "reported",
    notes: "",
    steps: [{ ...EMPTY_STEP }],
  };
}

function parseMcp(value: string): Pick<Draft, "mcpMode" | "mcpNames"> {
  if (value === "none" || value === "all") return { mcpMode: value, mcpNames: [] };
  return {
    mcpMode: "specific",
    mcpNames: value
      .split(",")
      .map((name) => name.trim())
      .filter(Boolean),
  };
}

function draftFromDetail(detail: PipelineTemplateDetail): Draft {
  const mcp = parseMcp(detail.mcp);
  return {
    name: detail.name,
    description: detail.description,
    runner: detail.runner,
    tools: detail.tools,
    ...mcp,
    commit: detail.commit,
    result_status: detail.result_status,
    notes: detail.notes ?? "",
    steps: detail.steps.length > 0 ? detail.steps.map((step) => ({ ...step })) : [{ ...EMPTY_STEP }],
  };
}

function validateDraft(draft: Draft): string | null {
  if (!NAME_PATTERN.test(draft.name.trim()) || draft.name.trim().length > 64) {
    return "validationName";
  }
  if (!draft.description.trim() || draft.description.trim().length > 1000) {
    return "validationDescription";
  }
  if (draft.steps.length < 1 || draft.steps.length > 12) {
    return "validationSteps";
  }
  for (const step of draft.steps) {
    if (!STEP_NAME_PATTERN.test(step.name.trim()) || step.name.trim().length > 60) {
      return "validationStepName";
    }
    if (!step.title.trim() || step.title.trim().length > 200) {
      return "validationStepFields";
    }
    if (!step.skill || step.skill.length > 150) {
      return "validationStepFields";
    }
    if (!step.deliverable.trim() || step.deliverable.trim().length > 300) {
      return "validationStepFields";
    }
  }
  if (draft.mcpMode === "specific" && draft.mcpNames.length === 0) {
    return "validationMcp";
  }
  return null;
}

interface FieldProps {
  label: string;
  htmlFor?: string;
  hint?: string;
  children: ReactNode;
}

function Field({ label, htmlFor, hint, children }: FieldProps) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={htmlFor}>{label}</Label>
      {children}
      {hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

export function PipelinesPage() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [editingName, setEditingName] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft>(emptyDraft);
  const [formError, setFormError] = useState<string | null>(null);
  const [originalError, setOriginalError] = useState<string | null>(null);

  const templates = useQuery({
    queryKey: ["pipeline-templates"],
    queryFn: async () => (await api.get<PipelineTemplate[]>("/pipeline-templates")).data,
  });

  const skills = useQuery({
    queryKey: ["skills"],
    queryFn: async () => (await api.get<Skill[]>("/skills")).data,
  });

  const mcpServers = useQuery({
    queryKey: ["mcp-servers"],
    queryFn: async () => (await api.get<McpServer[]>("/mcp-servers")).data,
  });

  const enabledSkills = (skills.data ?? []).filter((skill) => skill.enabled);
  const usableMcpServers = (mcpServers.data ?? []).filter(
    (server) => server.enabled && server.transport !== "sse",
  );
  const usableMcpNames = usableMcpServers.map((server) => server.name);
  const unavailableMcpNames = new Set(
    draft.mcpNames.filter((name) => !usableMcpNames.includes(name)),
  );
  const mcpChoices = Array.from(new Set([...usableMcpNames, ...draft.mcpNames]));

  const invalidate = () =>
    void queryClient.invalidateQueries({ queryKey: ["pipeline-templates"] });

  const save = useMutation({
    mutationFn: async (payload: Record<string, unknown>) => {
      if (editingName) {
        return (
          await api.put<PipelineTemplateDetail>(`/pipeline-templates/${editingName}`, payload)
        ).data;
      }
      return (await api.post<PipelineTemplateDetail>("/pipeline-templates", payload)).data;
    },
    onSuccess: () => {
      toast.success(t("pipelines.saved"));
      setOpen(false);
      invalidate();
    },
    onError: (error: Error) => toast.error(error.message),
  });

  const patchDraft = (patch: Partial<Draft>) => {
    setFormError(null);
    setDraft((current) => ({ ...current, ...patch }));
  };

  const patchStep = (index: number, patch: Partial<PipelineTemplateStep>) => {
    setFormError(null);
    setDraft((current) => ({
      ...current,
      steps: current.steps.map((step, position) =>
        position === index ? { ...step, ...patch } : step,
      ),
    }));
  };

  const addStep = () => {
    setFormError(null);
    setDraft((current) =>
      current.steps.length >= 12
        ? current
        : { ...current, steps: [...current.steps, { ...EMPTY_STEP }] },
    );
  };

  const removeStep = (index: number) => {
    setFormError(null);
    setDraft((current) =>
      current.steps.length <= 1
        ? current
        : { ...current, steps: current.steps.filter((_, position) => position !== index) },
    );
  };

  const moveStep = (index: number, delta: number) => {
    const target = index + delta;
    setFormError(null);
    setDraft((current) => {
      if (target < 0 || target >= current.steps.length) return current;
      const steps = [...current.steps];
      [steps[index], steps[target]] = [steps[target], steps[index]];
      return { ...current, steps };
    });
  };

  const openCreate = () => {
    setEditingName(null);
    setDraft(emptyDraft());
    setFormError(null);
    setOriginalError(null);
    setOpen(true);
  };

  const openEdit = async (template: PipelineTemplate) => {
    try {
      const response = await api.get<PipelineTemplateDetail>(
        `/pipeline-templates/${template.name}`,
      );
      setEditingName(template.name);
      setDraft(draftFromDetail(response.data));
      setFormError(null);
      setOriginalError(
        response.data.valid ? null : (response.data.error || t("pipelines.invalid")),
      );
      setOpen(true);
    } catch (error) {
      toast.error((error as Error).message);
    }
  };

  const submit = () => {
    const error = validateDraft(draft);
    if (error) {
      setFormError(error);
      return;
    }
    setFormError(null);
    save.mutate({
      name: draft.name.trim(),
      description: draft.description.trim(),
      runner: draft.runner,
      tools: draft.tools,
      mcp: draft.mcpMode === "specific" ? draft.mcpNames.join(",") : draft.mcpMode,
      commit: draft.commit,
      result_status: draft.result_status,
      notes: draft.notes.trim(),
      steps: draft.steps.map((step) => ({
        name: step.name.trim(),
        title: step.title.trim(),
        skill: step.skill,
        deliverable: step.deliverable.trim(),
      })),
    });
  };

  const sourceLabel = (template: PipelineTemplate) =>
    template.source === "builtin" ? t("pipelines.builtin") : t("pipelines.custom");

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">{t("pipelines.title")}</h2>
          <p className="mt-1 text-sm text-muted-foreground">{t("pipelines.subtitle")}</p>
        </div>
        <div className="flex gap-2">
          <Button
            variant="outline"
            onClick={() => void templates.refetch()}
            disabled={templates.isFetching}
          >
            <RefreshCw className="size-4" /> {t("pipelines.refresh")}
          </Button>
          <Button onClick={openCreate}>
            <Plus className="size-4" /> {t("pipelines.create")}
          </Button>
        </div>
      </div>

      {templates.isLoading ? (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((index) => (
            <Skeleton key={index} className="h-44 w-full" />
          ))}
        </div>
      ) : templates.isError ? (
        <Card>
          <CardContent className="py-12 text-center text-sm text-muted-foreground">
            {t("pipelines.loadFailed")}
            <p className="mt-1 text-xs">{(templates.error as Error).message}</p>
          </CardContent>
        </Card>
      ) : (templates.data ?? []).length === 0 ? (
        <Card>
          <CardContent className="py-12 text-center text-sm text-muted-foreground">
            {t("pipelines.empty")}
          </CardContent>
        </Card>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {(templates.data ?? []).map((template) => (
            <Card
              key={template.name}
              className="cursor-pointer transition-colors hover:border-primary/40"
              onClick={() => void openEdit(template)}
            >
              <CardHeader>
                <div className="flex items-start justify-between gap-2">
                  <CardTitle className="font-mono text-sm">{template.name}</CardTitle>
                  <div className="flex flex-wrap items-center gap-1">
                    <Badge variant={template.source === "builtin" ? "secondary" : "info"}>
                      {sourceLabel(template)}
                    </Badge>
                    {template.valid ? null : (
                      <Badge variant="warning">
                        <TriangleAlert className="mr-1 size-3" />
                        {t("pipelines.invalid")}
                      </Badge>
                    )}
                  </div>
                </div>
                <CardDescription>
                  {template.description || t("common.noData")}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                <div className="flex flex-wrap gap-1">
                  <Badge variant="muted">
                    {t("pipelines.steps", { count: template.steps.length })}
                  </Badge>
                  <Badge variant="muted">
                    {t("pipelines.tools", { value: template.tools })}
                  </Badge>
                  <Badge variant="muted">{t("pipelines.mcp", { value: template.mcp })}</Badge>
                  <Badge variant={template.commit ? "success" : "muted"}>
                    {template.commit ? t("pipelines.commit") : t("pipelines.noCommit")}
                  </Badge>
                </div>
                {template.valid ? null : (
                  <p className="text-xs text-destructive">{template.error}</p>
                )}
                <Button
                  variant="outline"
                  size="sm"
                  onClick={(event) => {
                    event.stopPropagation();
                    void openEdit(template);
                  }}
                >
                  <Pencil className="size-3.5" /> {t("common.edit")}
                </Button>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <p className="text-xs text-muted-foreground">{t("pipelines.sseFooter")}</p>

      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title={editingName ? t("pipelines.editTitle") : t("pipelines.createTitle")}
        description={t("pipelines.contentHint")}
        className="max-w-5xl"
        footer={
          <>
            <Button variant="outline" onClick={() => setOpen(false)}>
              {t("common.cancel")}
            </Button>
            <Button disabled={save.isPending} onClick={submit}>
              {save.isPending ? t("common.saving") : t("pipelines.save")}
            </Button>
          </>
        }
      >
        <div className="space-y-5">
          {originalError !== null ? (
            <div className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm">
              <TriangleAlert className="mt-0.5 size-4 shrink-0 text-amber-600" />
              <span>{t("pipelines.invalidHint", { error: originalError })}</span>
            </div>
          ) : null}

          <div className="grid gap-4 md:grid-cols-2">
            <Field label={t("pipelines.nameLabel")} htmlFor="template-name" hint={t("pipelines.nameHint")}>
              <Input
                id="template-name"
                value={draft.name}
                maxLength={64}
                disabled={editingName !== null}
                onChange={(event) => patchDraft({ name: event.target.value })}
              />
            </Field>
            <Field label={t("pipelines.runnerLabel")} htmlFor="template-runner">
              <Select
                id="template-runner"
                value={draft.runner}
                onChange={(event) => patchDraft({ runner: event.target.value })}
              >
                <option value="cliver">cliver</option>
              </Select>
            </Field>
          </div>

          <Field
            label={t("pipelines.descriptionLabel")}
            htmlFor="template-description"
            hint={t("pipelines.descriptionHint")}
          >
            <Textarea
              id="template-description"
              className="min-h-20"
              maxLength={1000}
              value={draft.description}
              onChange={(event) => patchDraft({ description: event.target.value })}
            />
          </Field>

          <div className="grid gap-4 md:grid-cols-3">
            <Field label={t("pipelines.toolsLabel")} htmlFor="template-tools">
              <Select
                id="template-tools"
                value={draft.tools}
                onChange={(event) => patchDraft({ tools: event.target.value })}
              >
                <option value="read-only">{t("pipelines.toolsReadOnly")}</option>
                <option value="all">{t("pipelines.toolsAll")}</option>
                <option value="none">{t("pipelines.toolsNone")}</option>
              </Select>
            </Field>
            <Field label={t("pipelines.resultStatusLabel")} htmlFor="template-status">
              <Select
                id="template-status"
                value={draft.result_status}
                onChange={(event) => patchDraft({ result_status: event.target.value })}
              >
                <option value="reported">{t("pipelines.resultReported")}</option>
              </Select>
            </Field>
            <div className="space-y-1.5">
              <span className="text-sm font-medium">{t("pipelines.commitLabel")}</span>
              <label
                htmlFor="template-commit"
                className="flex h-9 items-center gap-2 rounded-md border border-input px-3 text-sm"
              >
                <input
                  id="template-commit"
                  type="checkbox"
                  className="size-4 rounded border-input"
                  checked={draft.commit}
                  onChange={(event) => patchDraft({ commit: event.target.checked })}
                />
                {draft.commit ? t("common.yes") : t("common.no")}
              </label>
            </div>
          </div>

          <div className="space-y-2">
            <Field label={t("pipelines.mcpLabel")} htmlFor="template-mcp-mode" hint={t("pipelines.mcpHint")}>
              <Select
                id="template-mcp-mode"
                value={draft.mcpMode}
                onChange={(event) => {
                  const mcpMode = event.target.value as McpMode;
                  patchDraft({
                    mcpMode,
                    mcpNames: mcpMode === "specific" ? draft.mcpNames : [],
                  });
                }}
              >
                <option value="none">{t("pipelines.mcpNone")}</option>
                <option value="all">{t("pipelines.mcpAll")}</option>
                <option value="specific">{t("pipelines.mcpSpecific")}</option>
              </Select>
            </Field>
            {draft.mcpMode === "specific" ? (
              <div className="space-y-2 rounded-md border p-3">
                <p className="text-xs font-medium text-muted-foreground">
                  {t("pipelines.mcpServers")}
                </p>
                {mcpChoices.length === 0 ? (
                  <p className="text-xs text-muted-foreground">{t("pipelines.noMcpServers")}</p>
                ) : (
                  <div className="grid gap-2 sm:grid-cols-2">
                    {mcpChoices.map((name) => (
                      <label key={name} className="flex items-center gap-2 text-sm">
                        <input
                          type="checkbox"
                          className="size-4 rounded border-input"
                          checked={draft.mcpNames.includes(name)}
                          onChange={(event) =>
                            patchDraft({
                              mcpNames: event.target.checked
                                ? [...draft.mcpNames, name]
                                : draft.mcpNames.filter((item) => item !== name),
                            })
                          }
                        />
                        <span className="font-mono text-xs">{name}</span>
                        {unavailableMcpNames.has(name) ? (
                          <span className="text-xs text-amber-600">
                            ({t("pipelines.unavailable")})
                          </span>
                        ) : null}
                      </label>
                    ))}
                  </div>
                )}
              </div>
            ) : null}
          </div>

          <Field label={t("pipelines.notesLabel")} htmlFor="template-notes" hint={t("pipelines.notesHint")}>
            <Textarea
              id="template-notes"
              className="min-h-24"
              maxLength={8000}
              value={draft.notes}
              onChange={(event) => patchDraft({ notes: event.target.value })}
            />
          </Field>

          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <Label>{t("pipelines.stepsLabel")}</Label>
              <Button
                variant="outline"
                size="sm"
                onClick={addStep}
                disabled={draft.steps.length >= 12}
              >
                <Plus className="size-3.5" /> {t("pipelines.addStep")}
              </Button>
            </div>
            {draft.steps.map((step, index) => (
              <div key={index} className="space-y-3 rounded-lg border p-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-muted-foreground">
                    {t("pipelines.stepNumber", { number: index + 1 })}
                  </span>
                  <div className="flex gap-1">
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={t("pipelines.moveUp")}
                      disabled={index === 0}
                      onClick={() => moveStep(index, -1)}
                    >
                      <ChevronUp className="size-4" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={t("pipelines.moveDown")}
                      disabled={index === draft.steps.length - 1}
                      onClick={() => moveStep(index, 1)}
                    >
                      <ChevronDown className="size-4" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={t("pipelines.removeStep")}
                      disabled={draft.steps.length <= 1}
                      onClick={() => removeStep(index)}
                    >
                      <Trash2 className="size-4" />
                    </Button>
                  </div>
                </div>
                <div className="grid gap-3 md:grid-cols-2">
                  <Field label={t("pipelines.stepName")}>
                    <Input
                      value={step.name}
                      maxLength={60}
                      placeholder="market"
                      onChange={(event) => patchStep(index, { name: event.target.value })}
                    />
                  </Field>
                  <Field label={t("pipelines.stepTitle")}>
                    <Input
                      value={step.title}
                      maxLength={200}
                      placeholder={t("pipelines.stepTitlePlaceholder")}
                      onChange={(event) => patchStep(index, { title: event.target.value })}
                    />
                  </Field>
                  <Field label={t("pipelines.stepSkill")}>
                    <Select
                      value={step.skill}
                      onChange={(event) => patchStep(index, { skill: event.target.value })}
                    >
                      <option value="">{t("pipelines.selectSkill")}</option>
                      {enabledSkills.map((skill) => (
                        <option key={skill.name} value={skill.name}>
                          {skill.name}
                        </option>
                      ))}
                      {step.skill && !enabledSkills.some((skill) => skill.name === step.skill) ? (
                        <option value={step.skill}>
                          {step.skill} ({t("pipelines.unavailable")})
                        </option>
                      ) : null}
                    </Select>
                  </Field>
                  <Field label={t("pipelines.stepDeliverable")}>
                    <Input
                      value={step.deliverable}
                      maxLength={300}
                      placeholder="docs/reports/{key}-report.md"
                      onChange={(event) =>
                        patchStep(index, { deliverable: event.target.value })
                      }
                    />
                  </Field>
                </div>
              </div>
            ))}
          </div>

          {formError ? (
            <p className="text-sm text-destructive">{t(`pipelines.${formError}`)}</p>
          ) : null}
        </div>
      </Modal>
    </div>
  );
}
