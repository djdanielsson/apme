/* Copyright Red Hat. Licensed under the Apache License, Version 2.0. */
import type { Entity } from "@backstage/catalog-model";
import type { ScmAuthApi } from "@backstage/integration-react";
import {
  defaultBranchFromEntity,
  normalizeRepoUrlFromEntity,
} from "../../common/repositoryIdentity";
import type { ApmeApi } from "../api/ApmeApi";
import { isManuallyRegisteredRepository } from "./isGitRepositoryEntity";

export async function resolveScanScmToken(
  entity: Entity,
  apmeApi: Pick<ApmeApi, "getProjectByRepoUrl">,
  scmAuthApi?: Pick<ScmAuthApi, "getCredentials">,
): Promise<string | undefined> {
  if (!isManuallyRegisteredRepository(entity)) return undefined;

  const repoUrl = normalizeRepoUrlFromEntity(entity);
  if (!repoUrl) throw new Error("Repository has no source URL");

  let lookupFailed = false;
  try {
    const project = await apmeApi.getProjectByRepoUrl(
      repoUrl,
      defaultBranchFromEntity(entity),
    );
    if (project?.has_scm_token === true) return undefined;
  } catch {
    lookupFailed = true;
  }

  if (scmAuthApi) {
    const credentials = await scmAuthApi.getCredentials({ url: repoUrl });
    const token = credentials.token?.trim();
    if (token) return token;
    if (!lookupFailed) {
      throw new Error("SCM read access is required to scan this repository");
    }
  } else if (!lookupFailed) {
    throw new Error("SCM authentication is unavailable for this repository");
  }

  // The operation still enforces caller SCM access when it uses an integration fallback.
  return undefined;
}
