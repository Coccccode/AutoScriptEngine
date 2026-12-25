#pragma once

#include "ase/ActionRegistry.hpp"

namespace ase
{

void registerBuiltinActions(ActionRegistry& registry);
int parseTemplateMatchMethod(const nlohmann::json& val, int fallback = 5 /* cv::TM_CCOEFF_NORMED */);

} // namespace ase
