#pragma once

enum class RepairTask { Install, Remove, Check, Run, Validate };
// An empty directory selects the original PnPUtil-only audio repair task.
HRESULT repairTask(RepairTask operation, const wchar_t *sessionDirectory = nullptr,
                   bool usbSession = false);
