#pragma once

#include <../../nrnconf.h>

#include "nrnmutdec.h"
#include "ocnotify.h"

#include <vector>
#include <numeric>
#include <algorithm>

using ParentVect = std::vector<double>;
struct Object;

class IvocVect {
  public:
    IvocVect(Object* obj = NULL);
    IvocVect(int, Object* obj = NULL);
    IvocVect(int, double, Object* obj = NULL);
    IvocVect(IvocVect&, Object* obj = NULL);
    // The implicit one would copy label_ (freed twice) and changes_, which
    // must never go back to a value a caller has seen.
    IvocVect& operator=(const IvocVect&) = delete;
    ~IvocVect();

    Object** temp_objvar();
    int buffer_size();
    void buffer_size(int);
    void label(const char*);

    inline double& elem(int n) {
        return vec_.at(n);
    }

    inline const std::vector<double>& vec() const {
        return vec_;
    }

    inline double const* data() const {
        return vec_.data();
    }

    inline double* data() {
        return vec_.data();
    }

    inline size_t size() const {
        return vec_.size();
    }

    inline void resize(size_t n) {
        if (n > vec_.size()) {
            notify_freed_val_array(vec_.data(), vec_.size());
        }
        vec_.resize(n);
        changed();
    }

    inline void resize(size_t n, double fill_value) {
        if (n > vec_.size()) {
            notify_freed_val_array(vec_.data(), vec_.size());
        }
        vec_.resize(n, fill_value);
        changed();
    }

    inline double& operator[](size_t index) {
        return vec_.at(index);
    }

    inline auto begin() const -> std::vector<double>::const_iterator {
        return vec_.begin();
    }

    inline auto end() const -> std::vector<double>::const_iterator {
        return vec_.end();
    }

    inline auto begin() -> std::vector<double>::iterator {
        return vec_.begin();
    }

    inline auto end() -> std::vector<double>::iterator {
        return vec_.end();
    }

    inline void push_back(double v) {
        vec_.push_back(v);
        changed();
    }

    // Append the values in [first, last) at the end.
    template <typename InputIterator>
    void append(InputIterator first, InputIterator last) {
        vec_.insert(vec_.end(), first, last);
        changed();
    }

    // Exchange the values with another Vector's.
    void swap(IvocVect& other) {
        vec_.swap(other.vec_);
        changed();
        other.changed();
    }

    // Goes up each time the size changes or the data may have moved
    // (nrn_vector_change_counter).
    inline const std::size_t& changes() const {
        return changes_;
    }

#if NRN_ENABLE_THREADS
    void mutconstruct(int mkmut) {
        if (!mut_)
            MUTCONSTRUCT(mkmut)
    }
#else
    void mutconstruct(int) {}
#endif
    void lock() {
        MUTLOCK
    }
    void unlock() {
        MUTUNLOCK
    }

  public:
    // intended as friend static Object** temp_objvar(IvocVect*);
    Object* obj_;  // so far only needed by record and play; not reffed
    char* label_;

  private:
    // Private so that every change of size goes through a method above, which
    // calls changed().
    std::vector<double> vec_;  // std::vector holding data
    std::size_t changes_{};    // see changed()

    // Call after anything that can change the size or move the data, so a
    // caller that keeps data() and size() knows to read them again
    // (nrn_vector_change_counter).
    void changed() {
        ++changes_;
    }

  public:
    MUTDEC
};

template <class InputIterator>
double var(InputIterator begin, InputIterator end) {
    const size_t size = end - begin;
    const double sum = std::accumulate(begin, end, 0.0);
    const double m = sum / size;

    double accum = 0.0;
    std::for_each(begin, end, [&](const double d) { accum += (d - m) * (d - m); });

    return accum / (size - 1);
}

template <class InputIterator>
double stdDev(InputIterator begin, InputIterator end) {
    return sqrt(var(begin, end));
}

extern void vector_delete(IvocVect*);
extern Object** vector_temp_objvar(IvocVect*);

extern int is_vector_arg(int);
extern Object** new_vect(IvocVect* v, ssize_t delta, ssize_t start, ssize_t step);

extern char* vector_get_label(IvocVect*);
extern void vector_set_label(IvocVect*, char*);

// olupton 2022-01-21: backwards compatibility
using Vect = IvocVect;
