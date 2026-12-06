CORE   := ../../components/coop_core
CFLAGS := -std=c11 -Wall -Wextra -Werror -O1 -g -fsanitize=address,undefined -I$(CORE)/include
SRCS   := test_main.c $(wildcard $(CORE)/*.c)

run: test_core
	./test_core

test_core: $(SRCS) $(wildcard $(CORE)/include/*.h)
	$(CC) $(CFLAGS) -o $@ $(SRCS)

clean:
	rm -f test_core

.PHONY: run clean
