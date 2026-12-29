#pragma once

#include "ase/ActionRegistry.hpp"

namespace ase
{
void validatePages(ExecutionContext& ctx);
ActionResult navigateToPage(ExecutionContext& ctx, const nlohmann::json& step);
} // namespace ase
