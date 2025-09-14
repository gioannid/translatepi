import queue
from typing import Generic, Tuple, TypeVar

T = TypeVar("T")
class MutableQueue (queue.Queue[T], Generic[T]):
    
    def __init__(self):
        super().__init__()
        if not self.mutex:
            raise AttributeError("Queue.mutex not found")

    def __len__(self) -> int:
        return len(self.queue)
    
    def peekAndRemoveIf(self, predicate) -> Tuple[T,bool]:
        with self.mutex:
            x = self.queue.popleft()
            if not predicate(x):
                self.queue.appendleft(x)
                return x, False
            else:
                return x, True
            
    def putUnique(self, item:T, position=None, substitute:bool=False, move:bool=False) -> bool:
        if substitute and position is None:
            raise IndexError("No item specified to substitute")
        if item is None:
            raise ValueError('"None" cannot be put to queue')
        with self.mutex:
            if move:
                if item in self.queue:
                    if item == position:
                        return True
                    self.queue.remove(item)
                else:
                    return False
            else:
                if item in self.queue:
                    return False
            if (position is None) or (position not in self.queue):
                self.queue.append(item)
            else:
                i = self.queue.index(position)
                if substitute:
                    self.queue.remove(position)
                self.queue.insert(i, item)
            return True
        
    def moveBefore(self, item:T, position) -> bool:
        return self.putUnique(item, position, move=True)
        
    def remove(self, item:T) -> bool:
        with self.mutex:
            try:
                self.queue.remove(item)
                return True
            except ValueError:
                return False
            
    def removeIf(self, predicate, first_n:int|None=None) -> list:
        with self.mutex:
            removed = []
            copy = self.queue.copy()
            for x in copy:
                if (first_n is not None) and (len(removed) >= first_n):
                    return removed
                if predicate(x):
                    self.queue.remove(x)
                    removed.append(x)
            return removed
        
    def processIf(self, predicate, action) -> list:
        with self.mutex:
            return [action(x) for x in self.queue if predicate(x)]