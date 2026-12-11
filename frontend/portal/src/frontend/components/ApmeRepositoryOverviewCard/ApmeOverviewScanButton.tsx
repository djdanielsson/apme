/* Copyright Red Hat. Licensed under the Apache License, Version 2.0. */
import { useEffect, useRef, useState } from "react";
import { Box, Button, Typography } from "@material-ui/core";
import { stringifyEntityRef, type Entity } from "@backstage/catalog-model";
import { useApiHolder } from "@backstage/core-plugin-api";
import { usePermission } from "@backstage/plugin-permission-react";
import { portalOperationsApiRef } from "@ansible/portal-extension-api";
import { apmeQualityScanOperation } from "../../../common/operations";

export function ApmeOverviewScanButton({
  entity,
  onScanAccepted,
}: Readonly<{
  entity: Entity;
  onScanAccepted: () => void;
}>) {
  const operations = useApiHolder().get(portalOperationsApiRef);
  const { allowed, loading } = usePermission({
    permission: apmeQualityScanOperation.permission,
  });
  const subjectRef = stringifyEntityRef(entity);
  const inFlight = useRef<symbol>();
  const [status, setStatus] = useState<"idle" | "starting" | "failed">("idle");

  useEffect(
    () => () => {
      inFlight.current = undefined;
    },
    [subjectRef],
  );

  if (!operations || loading || !allowed) return null;

  const startScan = async () => {
    if (inFlight.current) return;
    const request = Symbol();
    inFlight.current = request;
    setStatus("starting");
    try {
      await operations.execute(apmeQualityScanOperation.id, {
        subject: { entityRef: subjectRef },
      });
    } catch {
      if (inFlight.current === request) {
        inFlight.current = undefined;
        setStatus("failed");
      }
      return;
    }
    if (inFlight.current === request) {
      inFlight.current = undefined;
      setStatus("idle");
      onScanAccepted();
    }
  };

  return (
    <Box mt={1}>
      <Button
        variant="outlined"
        color="primary"
        size="small"
        disabled={status === "starting"}
        onClick={() => void startScan()}
      >
        {status === "starting" ? "Starting scan…" : "Start Scan"}
      </Button>
      {status === "failed" && (
        <Typography role="alert" variant="body2" color="error">
          Could not confirm that the scan started. Check scan history before
          retrying.
        </Typography>
      )}
    </Box>
  );
}
