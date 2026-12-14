#pragma once

enum class RepairTask { Install, Remove, Check, Run, Validate };
HRESULT repairTask(RepairTask operation);
