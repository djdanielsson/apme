/* Copyright Red Hat. Licensed under the Apache License, Version 2.0. */
import { useMemo, useState } from "react";
import { useApi } from "@backstage/core-plugin-api";
import type { Entity } from "@backstage/catalog-model";
import {
  Box,
  Button,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TablePagination,
  TableRow,
  TextField,
  Typography,
} from "@material-ui/core";
import { useAsyncRetry } from "react-use";
import type { CollectionRef, Project } from "../../../common/types";
import type { ApmeApi } from "../../api/ApmeApi";
import { apmeApiRef } from "../../api";
import {
  defaultBranchFromEntity,
  normalizeRepoUrlFromEntity,
} from "../../../common/repositoryIdentity";
import { mapPool } from "../../../common/mapPool";
import { ApmeOutlinedTableCard } from "../ApmeOutlinedTable";
import { CollectionScanFindings } from "./CollectionScanFindings";

type CollectionVersion = Pick<CollectionRef, "fqcn" | "version">;
type Usage = { project: Project; collection: CollectionRef };
type ScannedCollection = {
  fqcn: string;
  version: string;
  usages: Usage[];
};

const pageSize = 25;

async function loadScannedCollections(
  api: ApmeApi,
  repository?: Entity,
  filter?: CollectionVersion,
) {
  const repoUrl = repository && normalizeRepoUrlFromEntity(repository);
  const single =
    repoUrl && repository
      ? await api.getProjectByRepoUrl(
          repoUrl,
          defaultBranchFromEntity(repository),
        )
      : null;
  // The Portal project list includes only repositories this user can access.
  const projects = repository
    ? single
      ? [single]
      : []
    : await api.getProjects();
  const scanned = projects.filter(
    (project) => project.scan_count > 0 || project.latest_scan,
  );
  const results = await mapPool(scanned, 6, async (project) => {
    try {
      const { collections } = await api.getProjectDependencies(project.id);
      return { project, collections };
    } catch (error) {
      if (repository) throw error;
      return undefined;
    }
  });
  const byCollection = new Map<string, ScannedCollection>();
  for (const result of results) {
    if (!result) continue;
    for (const dependency of result.collections) {
      const fqcn = dependency.fqcn.toLowerCase();
      const version = dependency.version?.trim() || "Unknown";
      if (
        filter &&
        (fqcn !== filter.fqcn.toLowerCase() || version !== filter.version)
      ) {
        continue;
      }
      const key = JSON.stringify([fqcn, version]);
      const entry = byCollection.get(key) ?? { fqcn, version, usages: [] };
      if (
        !entry.usages.some(({ project }) => project.id === result.project.id)
      ) {
        entry.usages.push({ project: result.project, collection: dependency });
      }
      byCollection.set(key, entry);
    }
  }
  const collections = [...byCollection.values()].sort(
    (a, b) =>
      a.fqcn.localeCompare(b.fqcn) || a.version.localeCompare(b.version),
  );
  return {
    collections,
    incomplete: results.some((result) => !result),
    hasScans: scanned.length > 0,
  };
}

export function ScannedCollections({
  repository,
  collection,
}: Readonly<{ repository?: Entity; collection?: CollectionVersion }>) {
  const api = useApi(apmeApiRef);
  const filterFqcn = collection?.fqcn;
  const filterVersion = collection?.version;
  const { value, loading, error, retry } = useAsyncRetry(
    () =>
      loadScannedCollections(
        api,
        repository,
        filterFqcn && filterVersion
          ? { fqcn: filterFqcn, version: filterVersion }
          : undefined,
      ),
    [api, repository, filterFqcn, filterVersion],
  );
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState<Usage>();
  const rows = useMemo(() => {
    const search = query.trim().toLowerCase();
    return (value?.collections ?? []).filter(({ fqcn, version }) =>
      `${fqcn} ${version}`.toLowerCase().includes(search),
    );
  }, [value, query]);
  const visiblePage = Math.min(
    page,
    Math.max(0, Math.ceil(rows.length / pageSize) - 1),
  );
  const title = repository
    ? "Dependencies from latest scan"
    : "Collections from scans";

  return (
    <section aria-label={title}>
      <Typography variant="h6" component="h2" gutterBottom>
        {title}
      </Typography>
      {loading && (
        <Typography role="status">Loading scan dependencies…</Typography>
      )}
      {error && (
        <Box>
          <Typography role="alert">
            Could not load scan dependencies.
          </Typography>
          <Button onClick={retry}>Retry</Button>
        </Box>
      )}
      {value && (
        <>
          {value.incomplete && (
            <Box mb={1}>
              <Typography role="status">
                Some repository scans could not be loaded.
              </Typography>
              <Button size="small" onClick={retry}>
                Retry
              </Button>
            </Box>
          )}
          {!value.hasScans && (
            <Typography>
              {repository
                ? "Run a scan to discover collections for this repository."
                : "No repository scans available."}
            </Typography>
          )}
          {value.hasScans &&
            value.collections.length === 0 &&
            !value.incomplete && (
              <Typography>
                No matching collections were recorded in the latest scans.
              </Typography>
            )}
          {value.collections.length > 0 && (
            <ApmeOutlinedTableCard>
              {!repository && !collection && (
                <Box p={2}>
                  <TextField
                    label="Filter collections"
                    size="small"
                    variant="outlined"
                    value={query}
                    onChange={(event) => {
                      setQuery(event.target.value);
                      setPage(0);
                    }}
                  />
                </Box>
              )}
              <Table size="small" aria-label={title}>
                <TableHead>
                  <TableRow>
                    <TableCell>Collection</TableCell>
                    <TableCell>Version</TableCell>
                    <TableCell>{repository ? "Source" : "Used by"}</TableCell>
                    <TableCell>Findings</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {rows
                    .slice(visiblePage * pageSize, (visiblePage + 1) * pageSize)
                    .map((row) => (
                      <TableRow key={JSON.stringify([row.fqcn, row.version])}>
                        <TableCell component="th">
                          {row.fqcn}
                        </TableCell>
                        <TableCell>{row.version}</TableCell>
                        <TableCell>
                          {repository
                            ? row.usages[0].collection.source
                            : `${row.usages.length} ${row.usages.length === 1 ? "repository" : "repositories"}`}
                        </TableCell>
                        <TableCell>
                          {row.usages.map((usage) => (
                            <Box
                              key={usage.project.id}
                              display="flex"
                              alignItems="center"
                              style={{ gap: 8 }}
                            >
                              {!repository && (
                                <Typography variant="body2">
                                  {usage.project.name} · {usage.project.branch}
                                </Typography>
                              )}
                              <Button
                                size="small"
                                color="primary"
                                onClick={() => setSelected(usage)}
                              >
                                Review findings
                              </Button>
                            </Box>
                          ))}
                        </TableCell>
                      </TableRow>
                    ))}
                </TableBody>
              </Table>
              {rows.length === 0 && (
                <Box p={2}>No collections match this filter.</Box>
              )}
              {rows.length > pageSize && (
                <TablePagination
                  component="div"
                  count={rows.length}
                  rowsPerPage={pageSize}
                  rowsPerPageOptions={[pageSize]}
                  page={visiblePage}
                  onPageChange={(_event, next) => setPage(next)}
                />
              )}
            </ApmeOutlinedTableCard>
          )}
        </>
      )}
      {selected && (
        <CollectionScanFindings
          key={selected.project.id + ":" + selected.collection.fqcn}
          project={selected.project}
          collection={selected.collection}
          onClose={() => setSelected(undefined)}
        />
      )}
    </section>
  );
}
