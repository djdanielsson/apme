/* Copyright Red Hat. Licensed under the Apache License, Version 2.0. */
import "@testing-library/jest-dom";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { TestApiProvider } from "@backstage/test-utils";
import type { Entity } from "@backstage/catalog-model";
import { apmeApiRef } from "../../api";
import { ScannedCollections } from "./ScannedCollections";

jest.mock("../ViolationDetailModal", () => ({
  ViolationDetailModal: ({
    violations,
  }: {
    violations: { message: string }[];
  }) => (
    <div role="dialog">
      {violations.map((violation) => violation.message).join(", ")}
    </div>
  ),
}));

const repository: Entity = {
  apiVersion: "backstage.io/v1alpha1",
  kind: "Component",
  metadata: {
    name: "first-repo",
    annotations: { "github.com/project-slug": "example/first-repo" },
  },
  spec: { type: "git-repository", repository_default_branch: "main" },
};
const first = {
  id: "one",
  name: "First repository",
  branch: "main",
  scan_count: 1,
};
const second = {
  id: "two",
  name: "Second repository",
  branch: "stable",
  scan_count: 2,
};
const third = {
  id: "three",
  name: "Third repository",
  branch: "main",
  scan_count: 2,
};

function setup(props: Parameters<typeof ScannedCollections>[0] = {}) {
  const getProjects = jest.fn().mockResolvedValue([first, second, third]);
  const getProjectByRepoUrl = jest.fn().mockResolvedValue(first);
  const getProjectDependencies = jest.fn(async (id: string) => {
    if (id === "three") throw Error("Forbidden");
    return {
      collections: [
        {
          fqcn: "ansible.posix",
          version: id === "one" ? "2.1.0" : "2.2.0",
          source: "specified",
        },
      ],
    };
  });
  const getViolations = jest.fn().mockResolvedValue([
    {
      id: 1,
      validator_source: "collection_health",
      path: "ansible.posix",
      message: "Review this collection",
    },
    {
      id: 2,
      validator_source: "collection_health",
      path: "ansible.utils",
      message: "A different collection",
    },
  ]);
  render(
    <TestApiProvider
      apis={[
        [
          apmeApiRef,
          {
            getProjects,
            getProjectByRepoUrl,
            getProjectDependencies,
            getViolations,
            getRules: jest.fn().mockResolvedValue([]),
          },
        ],
      ]}
    >
      <ScannedCollections {...props} />
    </TestApiProvider>,
  );
  return {
    getProjects,
    getProjectByRepoUrl,
    getProjectDependencies,
    getViolations,
  };
}

it("uses the current repository's scan and reviews only findings for the selected collection", async () => {
  const api = setup({ repository });
  expect(await screen.findByText("ansible.posix")).toBeInTheDocument();
  expect(api.getProjectByRepoUrl).toHaveBeenCalledWith(
    "https://github.com/example/first-repo",
    "main",
  );
  expect(api.getProjects).not.toHaveBeenCalled();
  expect(api.getProjectDependencies).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Review findings" }));
  expect(await screen.findByText("Review this collection")).toBeInTheDocument();
  expect(api.getViolations).toHaveBeenCalledWith("one", {
    limit: 500,
    offset: 0,
  });
});

it("lists versions separately and omits repository data when access changes", async () => {
  const api = setup();
  const firstRow = await screen.findByRole("row", {
    name: /ansible.posix 2.1.0/i,
  });
  const secondRow = screen.getByRole("row", { name: /ansible.posix 2.2.0/i });
  expect(firstRow).toHaveTextContent("First repository");
  expect(secondRow).toHaveTextContent("Second repository");
  expect(screen.queryByText(/Third repository/)).not.toBeInTheDocument();
  fireEvent.click(
    within(secondRow).getByRole("button", { name: "Review findings" }),
  );
  expect(await screen.findByText("Review this collection")).toBeInTheDocument();
  expect(api.getViolations).toHaveBeenCalledWith("two", {
    limit: 500,
    offset: 0,
  });
});

it("limits a catalog collection's findings to its version", async () => {
  setup({ collection: { fqcn: "ansible.posix", version: "2.2.0" } });
  expect(await screen.findByText(/Second repository/)).toBeInTheDocument();
  expect(screen.queryByText("2.1.0")).not.toBeInTheDocument();
});
