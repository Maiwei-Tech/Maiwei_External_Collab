<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import type {
  ApprovalField,
  ApprovalFlowNode,
  ApprovalFlowSchema
} from "../../types";

const props = defineProps<{
  modelValue: ApprovalFlowSchema;
  formFields?: ApprovalField[];
}>();
const emit = defineEmits<{
  (e: "update:modelValue", value: ApprovalFlowSchema): void;
}>();

const selectedKey = ref("");

const nodeTypes = [
  { label: "提交", value: "submit" },
  { label: "审批", value: "approval" },
  { label: "办理", value: "handler" },
  { label: "抄送", value: "cc" },
  { label: "条件", value: "condition" },
  { label: "结束", value: "end" }
] as const;

const strategyOptions = [
  { label: "任一人同意即可", value: "any" },
  { label: "所有人依次/并行都需同意", value: "all" },
  { label: "按顺序审批", value: "sequence" }
];

const ruleTypes = [
  { label: "按姓名指定", value: "users_by_name" },
  { label: "发起人本人", value: "initiator" },
  { label: "表单联系人字段", value: "form_user_field" },
  { label: "上一处理人", value: "previous_handler" },
  { label: "按用户 ID", value: "users" },
  { label: "按部门 ID", value: "department" },
  { label: "按角色 code", value: "role" },
  { label: "部门负责人 ID", value: "department_head" }
];

const operators = [
  { label: "等于", value: "=" },
  { label: "不等于", value: "!=" },
  { label: "大于", value: ">" },
  { label: "大于等于", value: ">=" },
  { label: "小于", value: "<" },
  { label: "小于等于", value: "<=" },
  { label: "包含", value: "contains" },
  { label: "不包含", value: "not_contains" },
  { label: "为空", value: "empty" },
  { label: "不为空", value: "not_empty" }
];

const nodes = computed(() => props.modelValue.nodes || []);
const selectedNode = computed(
  () => nodes.value.find(node => node.key === selectedKey.value) || null
);
const selectableTargets = computed(() =>
  nodes.value.filter(node => node.key !== selectedKey.value)
);
const userFields = computed(() =>
  (props.formFields || []).filter(field => field.type === "user")
);

watch(
  () => nodes.value.map(node => node.key).join(","),
  () => {
    if (!nodes.value.length) {
      selectedKey.value = "";
      return;
    }
    if (!selectedNode.value) selectedKey.value = nodes.value[0].key;
  },
  { immediate: true }
);

function normalizeKey(input: string, fallback: string) {
  const key = String(input || "")
    .trim()
    .replace(/\s+/g, "_")
    .replace(/[^A-Za-z0-9_]/g, "");
  return key || fallback;
}

function defaultName(type: ApprovalFlowNode["type"]) {
  return nodeTypes.find(item => item.value === type)?.label || "节点";
}

function defaultNode(
  type: ApprovalFlowNode["type"] = "approval"
): ApprovalFlowNode {
  const key = `${type}_${Date.now().toString(36).slice(-5)}`;
  const node: ApprovalFlowNode = { key, type, name: defaultName(type) };
  if (type === "approval" || type === "handler") {
    node.strategy = "any";
    node.assignee_rule = { type: "users_by_name", names: [] };
  }
  if (type === "cc") node.assignee_rule = { type: "users_by_name", names: [] };
  if (type === "condition") node.branches = [];
  return node;
}

function normalizeNodes(raw: ApprovalFlowNode[]) {
  return raw.map((node, index) => {
    const nextNode = raw[index + 1];
    const copy: ApprovalFlowNode = { ...node };
    if (copy.type === "end") {
      delete copy.next;
      return copy;
    }
    if (copy.type === "condition") {
      const branches = [...(copy.branches || [])];
      if (!branches.length && nextNode)
        branches.push({ default: true, next: nextNode.key });
      copy.branches = branches.map(branch => ({
        ...branch,
        next: branch.next || nextNode?.key || ""
      }));
      delete copy.next;
      return copy;
    }
    copy.next = nextNode?.key;
    return copy;
  });
}

function emitNodes(next: ApprovalFlowNode[]) {
  emit("update:modelValue", { nodes: normalizeNodes(next) });
}

function ensureBaseNodes() {
  if (nodes.value.length) return;
  const submit = defaultNode("submit");
  const end = defaultNode("end");
  submit.key = "submit";
  submit.name = "提交";
  end.key = "end";
  end.name = "结束";
  emitNodes([submit, end]);
}

function addNode(
  afterIndex: number,
  type: ApprovalFlowNode["type"] = "approval"
) {
  const next = [...nodes.value];
  const node = defaultNode(type);
  next.splice(afterIndex + 1, 0, node);
  emitNodes(next);
  selectedKey.value = node.key;
}

function toNodeType(value: unknown): ApprovalFlowNode["type"] {
  const raw = String(value);
  return nodeTypes.some(item => item.value === raw)
    ? (raw as ApprovalFlowNode["type"])
    : "approval";
}

function addNodeFromCommand(afterIndex: number, value: unknown) {
  addNode(afterIndex, toNodeType(value));
}

function removeNode(key: string) {
  const node = nodes.value.find(item => item.key === key);
  if (!node || node.type === "submit" || node.type === "end") return;
  const index = nodes.value.findIndex(item => item.key === key);
  const next = nodes.value.filter(item => item.key !== key);
  emitNodes(next);
  selectedKey.value = next[Math.min(index, next.length - 1)]?.key || "";
}

function moveNode(key: string, direction: -1 | 1) {
  const index = nodes.value.findIndex(item => item.key === key);
  const target = index + direction;
  const node = nodes.value[index];
  if (!node || node.type === "submit" || node.type === "end") return;
  if (target <= 0 || target >= nodes.value.length - 1) return;
  const next = [...nodes.value];
  [next[index], next[target]] = [next[target], next[index]];
  emitNodes(next);
}

function updateNode(key: string, patch: Partial<ApprovalFlowNode>) {
  emitNodes(
    nodes.value.map(node => (node.key === key ? { ...node, ...patch } : node))
  );
}

function changeNodeKey(oldKey: string, value: string) {
  const nextKey = normalizeKey(value, oldKey);
  if (nextKey !== oldKey && nodes.value.some(node => node.key === nextKey))
    return;
  const next = nodes.value.map(node => {
    const copy = { ...node };
    if (copy.key === oldKey) copy.key = nextKey;
    if (copy.next === oldKey) copy.next = nextKey;
    if (copy.branches) {
      copy.branches = copy.branches.map(branch => ({
        ...branch,
        next: branch.next === oldKey ? nextKey : branch.next
      }));
    }
    return copy;
  });
  emitNodes(next);
  selectedKey.value = nextKey;
}

function changeType(node: ApprovalFlowNode, type: ApprovalFlowNode["type"]) {
  const patch: Partial<ApprovalFlowNode> = {
    type,
    name: node.name || defaultName(type)
  };
  if (type === "approval" || type === "handler") {
    patch.strategy = node.strategy || "any";
    patch.assignee_rule = node.assignee_rule || {
      type: "users_by_name",
      names: []
    };
  } else if (type === "cc") {
    patch.assignee_rule = node.assignee_rule || {
      type: "users_by_name",
      names: []
    };
    patch.strategy = undefined;
  } else if (type === "condition") {
    patch.branches = node.branches || [];
    patch.assignee_rule = undefined;
    patch.strategy = undefined;
  } else {
    patch.assignee_rule = undefined;
    patch.strategy = undefined;
    patch.branches = undefined;
  }
  updateNode(node.key, patch);
}

function changeTypeFromValue(node: ApprovalFlowNode, value: unknown) {
  changeType(node, toNodeType(value));
}

function updateStrategy(node: ApprovalFlowNode, value: unknown) {
  updateNode(node.key, {
    strategy: String(value) as ApprovalFlowNode["strategy"]
  });
}

function ruleOf(node: ApprovalFlowNode) {
  return node.assignee_rule || { type: "users_by_name", names: [] };
}

function updateRule(node: ApprovalFlowNode, patch: Record<string, any>) {
  updateNode(node.key, { assignee_rule: { ...ruleOf(node), ...patch } });
}

function namesText(node: ApprovalFlowNode) {
  return (ruleOf(node).names || []).join("\n");
}

function updateNames(node: ApprovalFlowNode, raw: string) {
  const names = raw
    .split(/[\n,，]/)
    .map(name => name.trim())
    .filter(Boolean);
  updateRule(node, { type: "users_by_name", names });
}

function idsText(node: ApprovalFlowNode, key: "user_ids" | "department_ids") {
  return (ruleOf(node)[key] || []).join(",");
}

function updateIds(
  node: ApprovalFlowNode,
  key: "user_ids" | "department_ids",
  raw: string
) {
  const ids = raw
    .split(/[\n,，]/)
    .map(item => Number(item.trim()))
    .filter(id => Number.isFinite(id));
  updateRule(node, { [key]: ids });
}

function roleCodesText(node: ApprovalFlowNode) {
  return (ruleOf(node).role_codes || []).join(",");
}

function updateRoleCodes(node: ApprovalFlowNode, raw: string) {
  const role_codes = raw
    .split(/[\n,，]/)
    .map(item => item.trim())
    .filter(Boolean);
  updateRule(node, { role_codes });
}

function addBranch(node: ApprovalFlowNode) {
  const next =
    nodes.value[nodes.value.findIndex(item => item.key === node.key) + 1]
      ?.key || "";
  const branches = [
    ...(node.branches || []),
    {
      condition: { field: "", operator: "=", value: "" },
      next,
      default: !(node.branches || []).length
    }
  ];
  updateNode(node.key, { branches });
}

function updateBranch(
  node: ApprovalFlowNode,
  index: number,
  patch: Record<string, any>
) {
  const branches = [...(node.branches || [])];
  branches[index] = { ...branches[index], ...patch };
  updateNode(node.key, { branches });
}

function updateBranchCondition(
  node: ApprovalFlowNode,
  index: number,
  patch: Record<string, any>
) {
  const branch = ((node.branches || [])[index] || {}) as {
    condition?: Record<string, any>;
  };
  updateBranch(node, index, {
    condition: { ...(branch.condition || {}), ...patch }
  });
}

function removeBranch(node: ApprovalFlowNode, index: number) {
  updateNode(node.key, {
    branches: (node.branches || []).filter((_, idx) => idx !== index)
  });
}

onMounted(ensureBaseNodes);
</script>

<template>
  <div class="flow-design">
    <main class="flow-canvas">
      <div v-for="(node, index) in nodes" :key="node.key" class="flow-item">
        <button
          class="flow-node"
          :class="[node.type, { active: selectedKey === node.key }]"
          type="button"
          @click="selectedKey = node.key"
        >
          <strong>{{ node.name }}</strong>
          <span>{{
            nodeTypes.find(item => item.value === node.type)?.label || node.type
          }}</span>
          <em v-if="node.assignee_rule?.type === 'users_by_name'">
            {{ (node.assignee_rule.names || []).join("、") || "未配置人员" }}
          </em>
          <em v-else-if="node.assignee_rule?.type">{{
            ruleTypes.find(item => item.value === node.assignee_rule?.type)
              ?.label
          }}</em>
        </button>
        <div v-if="index < nodes.length - 1" class="insert-line">
          <el-dropdown
            trigger="click"
            @command="type => addNodeFromCommand(index, type)"
          >
            <el-button circle size="small">+</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="approval">审批</el-dropdown-item>
                <el-dropdown-item command="handler">办理</el-dropdown-item>
                <el-dropdown-item command="cc">抄送</el-dropdown-item>
                <el-dropdown-item command="condition">条件</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </div>
    </main>

    <aside class="node-inspector">
      <template v-if="selectedNode">
        <div class="panel-title">节点设置</div>
        <el-form label-position="top">
          <el-form-item label="节点名称">
            <el-input
              :model-value="selectedNode.name"
              @update:model-value="
                value => updateNode(selectedNode.key, { name: value })
              "
            />
          </el-form-item>
          <el-form-item label="节点 key">
            <el-input
              :model-value="selectedNode.key"
              :disabled="
                selectedNode.type === 'submit' || selectedNode.type === 'end'
              "
              @change="value => changeNodeKey(selectedNode.key, String(value))"
            />
          </el-form-item>
          <el-form-item label="节点类型">
            <el-select
              :model-value="selectedNode.type"
              :disabled="
                selectedNode.type === 'submit' || selectedNode.type === 'end'
              "
              @update:model-value="
                value => changeTypeFromValue(selectedNode, value)
              "
            >
              <el-option
                v-for="item in nodeTypes"
                :key="item.value"
                :label="item.label"
                :value="item.value"
              />
            </el-select>
          </el-form-item>

          <template v-if="['approval', 'handler'].includes(selectedNode.type)">
            <el-form-item label="审批方式">
              <el-select
                :model-value="selectedNode.strategy || 'any'"
                @update:model-value="
                  value => updateStrategy(selectedNode, value)
                "
              >
                <el-option
                  v-for="item in strategyOptions"
                  :key="item.value"
                  :label="item.label"
                  :value="item.value"
                />
              </el-select>
            </el-form-item>
          </template>

          <template
            v-if="['approval', 'handler', 'cc'].includes(selectedNode.type)"
          >
            <el-form-item label="人员规则">
              <el-select
                :model-value="ruleOf(selectedNode).type || 'users_by_name'"
                @update:model-value="
                  value => updateRule(selectedNode, { type: value })
                "
              >
                <el-option
                  v-for="item in ruleTypes"
                  :key="item.value"
                  :label="item.label"
                  :value="item.value"
                />
              </el-select>
            </el-form-item>
            <el-form-item
              v-if="ruleOf(selectedNode).type === 'users_by_name'"
              label="姓名"
            >
              <el-input
                type="textarea"
                :rows="5"
                :model-value="namesText(selectedNode)"
                placeholder="每行一个姓名"
                @update:model-value="value => updateNames(selectedNode, value)"
              />
            </el-form-item>
            <el-form-item
              v-if="ruleOf(selectedNode).type === 'users'"
              label="用户 ID"
            >
              <el-input
                :model-value="idsText(selectedNode, 'user_ids')"
                placeholder="1,2,3"
                @update:model-value="
                  value => updateIds(selectedNode, 'user_ids', value)
                "
              />
            </el-form-item>
            <el-form-item
              v-if="
                ruleOf(selectedNode).type === 'department' ||
                ruleOf(selectedNode).type === 'department_head'
              "
              label="部门 ID"
            >
              <el-input
                :model-value="idsText(selectedNode, 'department_ids')"
                placeholder="1,2,3"
                @update:model-value="
                  value => updateIds(selectedNode, 'department_ids', value)
                "
              />
            </el-form-item>
            <el-form-item
              v-if="ruleOf(selectedNode).type === 'role'"
              label="角色 code"
            >
              <el-input
                :model-value="roleCodesText(selectedNode)"
                placeholder="admin,user"
                @update:model-value="
                  value => updateRoleCodes(selectedNode, value)
                "
              />
            </el-form-item>
            <el-form-item
              v-if="ruleOf(selectedNode).type === 'form_user_field'"
              label="表单联系人字段"
            >
              <el-select
                :model-value="ruleOf(selectedNode).field_key"
                placeholder="请选择"
                @update:model-value="
                  value => updateRule(selectedNode, { field_key: value })
                "
              >
                <el-option
                  v-for="field in userFields"
                  :key="field.key"
                  :label="field.label"
                  :value="field.key"
                />
              </el-select>
            </el-form-item>
          </template>

          <template v-if="selectedNode.type === 'condition'">
            <div class="branch-head">
              <span>条件分支</span>
              <el-button size="small" @click="addBranch(selectedNode)"
                >添加</el-button
              >
            </div>
            <div
              v-for="(branch, index) in selectedNode.branches || []"
              :key="index"
              class="branch-row"
            >
              <el-checkbox
                :model-value="!!branch.default"
                @update:model-value="
                  value =>
                    updateBranch(selectedNode, index, {
                      default: Boolean(value)
                    })
                "
              >
                默认分支
              </el-checkbox>
              <template v-if="!branch.default">
                <el-select
                  :model-value="branch.condition?.field"
                  placeholder="字段"
                  @update:model-value="
                    value =>
                      updateBranchCondition(selectedNode, index, {
                        field: value
                      })
                  "
                >
                  <el-option
                    v-for="field in formFields || []"
                    :key="field.key"
                    :label="field.label"
                    :value="field.key"
                  />
                </el-select>
                <el-select
                  :model-value="branch.condition?.operator || '='"
                  @update:model-value="
                    value =>
                      updateBranchCondition(selectedNode, index, {
                        operator: value
                      })
                  "
                >
                  <el-option
                    v-for="op in operators"
                    :key="op.value"
                    :label="op.label"
                    :value="op.value"
                  />
                </el-select>
                <el-input
                  v-if="
                    !['empty', 'not_empty'].includes(branch.condition?.operator)
                  "
                  :model-value="branch.condition?.value"
                  placeholder="值"
                  @update:model-value="
                    value =>
                      updateBranchCondition(selectedNode, index, { value })
                  "
                />
              </template>
              <el-select
                :model-value="branch.next"
                placeholder="下一节点"
                @update:model-value="
                  value => updateBranch(selectedNode, index, { next: value })
                "
              >
                <el-option
                  v-for="target in selectableTargets"
                  :key="target.key"
                  :label="target.name"
                  :value="target.key"
                />
              </el-select>
              <el-button
                link
                type="danger"
                @click="removeBranch(selectedNode, index)"
                >删除</el-button
              >
            </div>
          </template>

          <div class="node-actions">
            <el-button
              :disabled="
                selectedNode.type === 'submit' || selectedNode.type === 'end'
              "
              @click="moveNode(selectedNode.key, -1)"
              >上移</el-button
            >
            <el-button
              :disabled="
                selectedNode.type === 'submit' || selectedNode.type === 'end'
              "
              @click="moveNode(selectedNode.key, 1)"
              >下移</el-button
            >
            <el-button
              type="danger"
              plain
              :disabled="
                selectedNode.type === 'submit' || selectedNode.type === 'end'
              "
              @click="removeNode(selectedNode.key)"
              >删除</el-button
            >
          </div>
        </el-form>
      </template>
      <el-empty v-else description="选择一个节点" />
    </aside>
  </div>
</template>

<style scoped>
.flow-design {
  display: grid;
  grid-template-columns: minmax(360px, 1fr) 360px;
  gap: 16px;
  min-height: 640px;
}
.flow-canvas {
  display: grid;
  align-content: start;
  justify-items: center;
  min-height: 620px;
  padding: 22px;
  overflow: auto;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: color-mix(in srgb, var(--surface-base) 92%, var(--ink-muted));
}
.flow-item {
  display: grid;
  justify-items: center;
}
.flow-node {
  width: 240px;
  display: grid;
  gap: 4px;
  padding: 12px;
  border: 2px solid var(--line-strong);
  border-radius: 8px;
  background: var(--surface-panel);
  color: var(--ink-body);
  text-align: left;
  cursor: pointer;
}
.flow-node.active {
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-600) 18%, transparent);
}
.flow-node.approval,
.flow-node.handler {
  border-color: var(--warning);
}
.flow-node.cc {
  border-color: var(--brand-600);
}
.flow-node.condition {
  border-color: var(--success);
}
.flow-node strong {
  font-size: 14px;
  color: var(--ink-strong);
}
.flow-node span,
.flow-node em {
  overflow: hidden;
  color: var(--ink-muted);
  font-size: 13px;
  font-style: normal;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.insert-line {
  min-height: 54px;
  display: grid;
  place-items: center;
}
.insert-line::before,
.insert-line::after {
  content: "";
  width: 1px;
  height: 12px;
  display: block;
  background: var(--line-strong);
}
.node-inspector {
  align-self: start;
  max-height: 720px;
  overflow: auto;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-panel);
}
.panel-title {
  margin-bottom: 10px;
  color: var(--ink-strong);
  font-size: 15px;
  font-weight: 650;
}
.node-actions {
  display: flex;
  gap: 8px;
}
.branch-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 8px 0;
  color: var(--ink-strong);
  font-size: 14px;
  font-weight: 650;
}
.branch-row {
  display: grid;
  gap: 8px;
  padding: 10px 0;
  border-top: 1px solid var(--line);
}
@media (max-width: 1100px) {
  .flow-design {
    grid-template-columns: 1fr;
  }
}
</style>
