#include "ase/Random.hpp"

#include <algorithm>
#include <random>

namespace ase
{

namespace
{
std::mt19937& threadRng()
{
	thread_local std::mt19937 engine([] {
		std::random_device rd;
		std::seed_seq seq{ rd(), rd(), rd(), rd() };
		return std::mt19937(seq);
	}());
	return engine;
}
} // namespace

int Random::rangeInt(int minVal, int maxVal)
{
	if (minVal > maxVal)
	{
		std::swap(minVal, maxVal);
	}
	if (minVal == maxVal)
	{
		return minVal;
	}
	std::uniform_int_distribution<int> dist(minVal, maxVal);
	return dist(threadRng());
}

double Random::rangeDouble(double minVal, double maxVal)
{
	if (minVal > maxVal)
	{
		std::swap(minVal, maxVal);
	}
	if (minVal == maxVal)
	{
		return minVal;
	}
	std::uniform_real_distribution<double> dist(minVal, maxVal);
	return dist(threadRng());
}

} // namespace ase
