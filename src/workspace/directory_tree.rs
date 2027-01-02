use std::collections::BTreeMap;

use crate::workspace::WorkspaceDirectoryRead;

#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct WorkspaceDirectoryTreeLine {
    pub depth: usize,
    pub name: String,
    pub kind: &'static str,
    pub omitted_entries: Option<usize>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct WorkspaceDirectoryTreeRead {
    pub path: String,
    pub lines: Vec<WorkspaceDirectoryTreeLine>,
    pub child_limit: usize,
    pub scanned_entries: usize,
    pub limited_directories: usize,
    pub omitted_entries: usize,
    pub scan_truncated: bool,
}

pub(crate) fn build_directory_tree(
    listing: WorkspaceDirectoryRead,
    child_limit: usize,
) -> WorkspaceDirectoryTreeRead {
    let mut root = DirectoryNode::new();
    for entry in &listing.entries {
        let relative = get_relative_entry_path(&listing.path, &entry.path);
        if !relative.is_empty() {
            root.insert(relative, entry.kind);
        }
    }

    let mut lines = Vec::new();
    render_children(&root, 0, child_limit, &mut lines);
    let omitted = lines.iter().filter_map(|line| line.omitted_entries);

    WorkspaceDirectoryTreeRead {
        limited_directories: omitted.clone().count(),
        omitted_entries: omitted.sum(),
        child_limit,
        path: listing.path,
        lines,
        scanned_entries: listing.entries.len(),
        scan_truncated: listing.truncated,
    }
}

#[derive(Debug)]
struct DirectoryNode {
    kind: &'static str,
    children: BTreeMap<String, Self>,
}

impl DirectoryNode {
    fn new() -> Self {
        Self {
            kind: "directory",
            children: BTreeMap::new(),
        }
    }

    fn insert(&mut self, path: &str, kind: &'static str) {
        let mut node = self;
        for part in path.split('/') {
            node = node
                .children
                .entry(part.to_owned())
                .or_insert_with(Self::new);
        }
        node.kind = kind;
    }
}

fn get_relative_entry_path<'a>(root: &str, entry: &'a str) -> &'a str {
    if root == "." {
        return entry;
    }
    entry
        .strip_prefix(root.trim_end_matches('/'))
        .and_then(|relative| relative.strip_prefix('/'))
        .unwrap_or(entry)
}

fn render_children(
    node: &DirectoryNode,
    depth: usize,
    child_limit: usize,
    lines: &mut Vec<WorkspaceDirectoryTreeLine>,
) {
    if depth > 0 && node.children.len() > child_limit {
        let omitted = node.children.len() - child_limit;
        for (name, child) in node.children.iter().take(child_limit - 1) {
            render_node(name, child, depth, child_limit, lines);
        }
        lines.push(WorkspaceDirectoryTreeLine {
            depth,
            name: String::new(),
            kind: "omitted",
            omitted_entries: Some(omitted),
        });
        if let Some((name, child)) = node.children.last_key_value() {
            render_node(name, child, depth, child_limit, lines);
        }
        return;
    }

    for (name, child) in &node.children {
        render_node(name, child, depth, child_limit, lines);
    }
}

fn render_node(
    name: &str,
    node: &DirectoryNode,
    depth: usize,
    child_limit: usize,
    lines: &mut Vec<WorkspaceDirectoryTreeLine>,
) {
    lines.push(WorkspaceDirectoryTreeLine {
        depth,
        name: name.to_owned(),
        kind: node.kind,
        omitted_entries: None,
    });
    if node.kind == "directory" {
        render_children(node, depth + 1, child_limit, lines);
    }
}
