// This may look like C code, but it is really -*- C++ -*-
/* 
Copyright (C) 1988 Free Software Foundation
    written by Dirk Grunwald (grunwald@cs.uiuc.edu)

This file is part of the GNU C++ Library.  This library is free
software; you can redistribute it and/or modify it under the terms of
the GNU Library General Public License as published by the Free
Software Foundation; either version 2 of the License, or (at your
option) any later version.  This library is distributed in the hope
that it will be useful, but WITHOUT ANY WARRANTY; without even the
implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR
PURPOSE.  See the GNU Library General Public License for more details.
You should have received a copy of the GNU Library General Public
License along with this library; if not, write to the Free Software
Foundation, 675 Mass Ave, Cambridge, MA 02139, USA.
*/
#pragma once

#include <cstdint>

#include "Random.h"

//
//	The interval [lo..hi)
// 

class DiscreteUniform: public Random {
    std::int64_t pLow;
    std::int64_t pHigh;
    double delta;
public:
    DiscreteUniform(std::int64_t low, std::int64_t high, RNG *gen);

    std::int64_t low();
    std::int64_t low(std::int64_t x);
    std::int64_t high();
    std::int64_t high(std::int64_t x);

    virtual double operator()();
};


inline DiscreteUniform::DiscreteUniform(std::int64_t low, std::int64_t high, RNG *gen)
: Random(gen)
{
    pLow = (low < high) ? low : high;
    pHigh = (low < high) ? high : low;
    delta = (pHigh - pLow) + 1;
}

inline std::int64_t DiscreteUniform::low() { return pLow; }

inline std::int64_t DiscreteUniform::low(std::int64_t x) {
  std::int64_t tmp = pLow;
  pLow = x;
  delta = (pHigh - pLow) + 1;
  return tmp;
}

inline std::int64_t DiscreteUniform::high() { return pHigh; }

inline std::int64_t DiscreteUniform::high(std::int64_t x) {
  std::int64_t tmp = pHigh;
  pHigh = x;
  delta = (pHigh - pLow) + 1;
  return tmp;
}
