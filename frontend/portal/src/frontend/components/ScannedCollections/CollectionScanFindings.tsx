/* Copyright Red Hat. Licensed under the Apache License, Version 2.0. */
import { useApi } from "@backstage/core-plugin-api";
import {
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
} from "@material-ui/core";
import { useAsyncRetry } from "react-use";
import type { CollectionRef, Project } from "../../../common/types";
import { apmeApiRef } from "../../api";
import { useViolationAcknowledge } from "../../hooks/useViolationAcknowledge";
import { fetchAllProjectViolations } from "../../utils/fetchAllProjectViolations";
import { buildRulesById } from "../../utils/gatewayRules";
import { violationsForCollection } from "../../utils/violationAnalytics";
import { ViolationDetailModal } from "../ViolationDetailModal";

export function CollectionScanFindings({
  project,
  collection,
  onClose,
}: Readonly<{
  project: Project;
  collection: CollectionRef;
  onClose: () => void;
}>) {
  const api = useApi(apmeApiRef);
  const {
    value: findings,
    error,
    retry,
  } = useAsyncRetry(async () => {
    const [violations, rules] = await Promise.all([
      fetchAllProjectViolations(api, project.id),
      api.getRules(),
    ]);
    return violationsForCollection(
      violations,
      collection.fqcn,
      buildRulesById(rules),
    );
  }, [api, project.id, collection.fqcn]);
  const { acknowledge, unacknowledge, acknowledgingId, isAcknowledged } =
    useViolationAcknowledge(project.id, undefined, findings);
  const title = `${collection.fqcn} ${collection.version}`.trim();

  if (!findings) {
    return (
      <Dialog
        open
        onClose={onClose}
        aria-labelledby="collection-findings-title"
      >
        <DialogTitle id="collection-findings-title">{title}</DialogTitle>
        <DialogContent>
          {error ? (
            <p role="alert">Could not load findings for {project.name}.</p>
          ) : (
            <p role="status">Loading findings for {project.name}…</p>
          )}
        </DialogContent>
        <DialogActions>
          {error && <Button onClick={retry}>Retry</Button>}
          <Button onClick={onClose}>Close</Button>
        </DialogActions>
      </Dialog>
    );
  }

  return (
    <ViolationDetailModal
      open
      title={title}
      subtitle={`${project.name} · ${project.branch}`}
      violations={findings}
      onClose={onClose}
      onAcknowledge={acknowledge}
      onUnacknowledge={unacknowledge}
      acknowledgingId={acknowledgingId}
      isAcknowledged={isAcknowledged}
    />
  );
}
